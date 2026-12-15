import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('cli', ROOT/'lib/harness_cli.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
# Captured before any test patches HOME, to prove tests never touch the real installation.
if os.name == 'nt':
    REAL_HOME = Path.home()  # The suite below is skipped on Windows.
else:
    import pwd
    REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
REAL_WATCH = [REAL_HOME/'.codex/AGENTS.md', REAL_HOME/'.claude/CLAUDE.md',
              REAL_HOME/'.local/share/workflow-harness/manifest.json', REAL_HOME/'.local/bin/workflow-harness']


def real_state():
    # Existence, size and mtime only; contents are never read.
    return [(str(p), p.exists(), p.stat().st_size if p.exists() else None, p.stat().st_mtime_ns if p.exists() else None)
            for p in REAL_WATCH]


def variant_source(base, tag, exit_code=None, version_file=None):
    """Copy the package with a different installer so install/update must delegate to it."""
    source = base/('variant ' + tag)
    for rel in cli.PACKAGE_FILES:
        target = source/rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/rel, target)
    version = cli.VERSION + '-' + tag
    (source/'VERSION').write_text((version_file or version) + '\n', encoding='utf-8')
    code = source/'lib/harness_cli.py'
    text = code.read_text(encoding='utf-8')
    replacements = [("VERSION = '" + cli.VERSION + "'", "VERSION = '" + version + "'"),
                    ('Project plans and shared memory live under', 'Project plans (variant ' + tag + ') and shared memory live under')]
    if exit_code is not None:
        replacements.append(('def main(argv=None):\n', 'def main(argv=None):\n    return ' + str(exit_code) + '\n'))
    for old, new in replacements:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    code.write_text(text, encoding='utf-8')
    return source, version

@unittest.skipIf(os.name == 'nt', 'Legacy macOS symlink suite; native Windows is covered by test_windows')
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='harness tests ')
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base/'home with spaces'
        self.home.mkdir()
        self.root = self.home/'installation'
        self.bin = self.home/'bin'
        self.env = patch.dict(os.environ, {'HOME': str(self.home)}, clear=False)
        self.env.start()
        self.codex = patch.dict(os.environ, {'CODEX_HOME': str(self.home/'.codex')})
        self.codex.start()
        self.claude = patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.home/'.claude')})
        self.claude.start()
        self.system = patch.object(cli.platform, 'system', return_value='Darwin')
        self.system.start()

    def tearDown(self):
        self.system.stop(); self.claude.stop(); self.codex.stop(); self.env.stop(); self.tmp.cleanup()

    def runcli(self, command, *extra, source=True):
        args = [command, '--root', str(self.root), '--yes']
        if command in ('install','update'):
            args += ['--bin-dir', str(self.bin)]
            if source:
                args += ['--source', str(ROOT)]
        return cli.main(args + list(extra))

    def test_full_lifecycle_preserves_outside_edits_and_project_memory(self):
        instructions = self.home/'.codex/AGENTS.md'
        instructions.parent.mkdir()
        instructions.write_text('Original instructions\n')
        self.runcli('install','--tool','both')
        self.runcli('install','--tool','both')
        self.runcli('status')
        instructions.write_text(instructions.read_text() + 'New personal instructions\n')
        repo = self.base/'repo'
        subprocess.run(['git','init','-q',str(repo)],check=True)
        self.runcli('init',str(repo))
        current = repo/'.harness/memory/current.md'
        current.write_text('Keep this memory')
        self.runcli('init',str(repo))
        self.runcli('uninstall')
        self.assertEqual(instructions.read_text(), 'Original instructions\nNew personal instructions\n')
        self.assertEqual(current.read_text(),'Keep this memory')
        self.assertFalse((self.bin/'workflow-harness').exists())
        self.runcli('install','--tool','codex')

    def test_dry_run_does_not_create_installation(self):
        self.runcli('install','--tool','codex','--dry-run')
        self.assertFalse(self.root.exists())
        self.assertFalse((self.home/'.codex').exists())

    def test_unowned_file_prevents_all_changes(self):
        p=self.home/'.claude/agents/implementation-reviewer.md'
        p.parent.mkdir(parents=True); p.write_text('User agent')
        with self.assertRaises(cli.Error):self.runcli('install','--tool','both')
        self.assertFalse(self.root.exists())
        self.assertFalse((self.home/'.codex/AGENTS.md').exists())
        self.assertEqual(p.read_text(),'User agent')

    def test_edited_managed_file_blocks_uninstall(self):
        self.runcli('install','--tool','codex')
        p=self.home/'.codex/agents/plan-reviewer.toml'
        p.write_text('User changed it')
        with self.assertRaises(cli.Error):self.runcli('uninstall')
        self.assertTrue((self.root/'manifest.json').exists())
        self.assertEqual(p.read_text(),'User changed it')

    def test_update_preserves_selection_and_previous_release(self):
        self.runcli('install','--tool','both')
        source=self.base/'new source'
        import shutil
        for rel in cli.PACKAGE_FILES:
            dst=source/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,dst)
        next_version = cli.VERSION + '-test'
        (source/'VERSION').write_text(next_version + '\n')
        self.runcli('update','--version',next_version,'--source',str(source),source=False)
        self.assertEqual(json.loads((self.root/'manifest.json').read_text())['selected_tools'],'both')
        self.assertTrue((self.root/'releases'/cli.VERSION).is_dir())
        self.runcli('uninstall')

    def test_known_development_link_is_restored(self):
        p=self.home/'.codex/agents/plan-reviewer.toml';p.parent.mkdir(parents=True)
        target=ROOT/'.codex/agents/plan-reviewer.toml';p.symlink_to(target)
        self.runcli('install','--tool','codex')
        self.assertFalse(p.is_symlink())
        self.runcli('uninstall')
        self.assertTrue(p.is_symlink());self.assertEqual(p.resolve(),target)

    def test_backup_symlink_conflict_leaves_no_lock(self):
        self.root.mkdir()
        outside=self.base/'outside';outside.mkdir()
        (self.root/'backups').symlink_to(outside)
        with self.assertRaises(cli.Error):cli.transaction(self.root,[])
        self.assertFalse((self.root/'.lock').exists())
        self.assertEqual(list(outside.iterdir()),[])

    def test_transaction_rolls_back_after_partial_failure(self):
        a=self.home/'a';b=self.home/'b';a.write_text('before')
        before=cli.snap(a)
        changes=[(a,before,cli.file_snap(b'after')),(b,cli.snap(b),cli.file_snap(b'new'))]
        original=cli.put
        def fail(path,value):
            if path==b:raise OSError('simulated disk failure')
            original(path,value)
        with patch.object(cli,'put',side_effect=fail):
            with self.assertRaises(OSError):cli.transaction(self.root,changes)
        self.assertEqual(a.read_text(),'before');self.assertFalse(b.exists())

    def test_archive_path_and_symlink_rejected(self):
        archive=self.base/'bad.tar.gz';dst=self.base/'extract';dst.mkdir()
        for name,kind in [('../escape',tarfile.REGTYPE),('VERSION',tarfile.SYMTYPE)]:
            with tarfile.open(archive,'w:gz') as tar:
                info=tarfile.TarInfo(name);info.type=kind;info.size=0;tar.addfile(info,io.BytesIO())
            with self.assertRaises(cli.Error):cli.unpack(archive,dst)
        self.assertFalse((self.base/'escape').exists())

    def test_checksum_failure_changes_nothing(self):
        archive=self.base/'asset';archive.write_bytes(b'invalid')
        sums=self.base/'SHA256SUMS';sums.write_text('0'*64+'  workflow-harness-v0.1.0.tar.gz\n')
        with self.assertRaises(cli.Error):
            self.runcli('install','--tool','codex','--version','v0.1.0','--archive',str(archive),'--checksums',str(sums),source=False)
        self.assertFalse(self.root.exists())

    def git(self, *parts, extra=()):
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *extra, *parts],
                       check=True, capture_output=True)

    def repo_with_commit(self, name):
        repo = self.base/name
        self.git('init', '-q', str(repo))
        self.git('-C', str(repo), 'commit', '--allow-empty', '-qm', 'init')
        return repo

    def test_init_linked_worktree_and_tracked_conflict(self):
        repo = self.repo_with_commit('repo')
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        self.runcli('init', str(worktree))
        self.assertTrue((repo/'.harness/memory/current.md').is_file())
        self.assertFalse((worktree/'.harness').exists())
        p = repo/'.harness/plans/tracked.md'; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('tracked')
        self.git('-C', str(repo), 'add', '-f', str(p))
        with self.assertRaisesRegex(cli.Error, 'Tracked .harness'): self.runcli('init', str(worktree))
        self.assertEqual(p.read_text(), 'tracked')

    def test_init_from_subdirectories_uses_main_worktree(self):
        repo = self.repo_with_commit('repo')
        (repo/'a/b').mkdir(parents=True)
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        (worktree/'sub').mkdir()
        self.runcli('init', str(repo/'a/b'))
        self.runcli('init', str(worktree/'sub'))
        self.assertTrue((repo/'.harness/memory/current.md').is_file())
        self.assertFalse((repo/'a/b/.harness').exists())
        self.assertFalse((worktree/'.harness').exists())
        self.assertFalse((worktree/'sub/.harness').exists())

    def test_linked_worktree_dry_run_reports_main_location_only(self):
        repo = self.repo_with_commit('repo')
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        exclude = Path(subprocess.check_output(['git', '-C', str(repo), 'rev-parse', '--git-path', 'info/exclude'], text=True).strip())
        exclude = exclude if exclude.is_absolute() else repo/exclude
        before = exclude.read_text() if exclude.exists() else None
        out = io.StringIO()
        with patch('sys.stdout', out): cli.main(['init', str(worktree), '--dry-run'])
        self.assertIn('using the main worktree', out.getvalue())
        self.assertIn('Initialize local workspace: ' + str((repo/'.harness').resolve()), out.getvalue())
        self.assertFalse((repo/'.harness').exists())
        self.assertFalse((worktree/'.harness').exists())
        self.assertEqual(exclude.read_text() if exclude.exists() else None, before)

    def test_common_dir_resolves_relative_to_start(self):
        repo = self.repo_with_commit('repo')
        (repo/'a/b').mkdir(parents=True)
        self.assertTrue(os.path.samefile(cli.common_dir(repo/'a/b'), repo/'.git'))
        with patch.object(cli, 'git', return_value='../../.git'):
            self.assertEqual(cli.common_dir(Path('/x/a/b')), Path('/x/a/b/../../.git'))

    def test_worktree_list_falls_back_without_nul_output(self):
        repo = self.repo_with_commit('repo')
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        real = cli.quiet_git
        def old_git(path, *parts):
            if '-z' in parts:
                raise subprocess.CalledProcessError(129, 'git')
            return real(path, *parts)
        with patch.object(cli, 'quiet_git', side_effect=old_git):
            self.assertEqual(cli.workspace_root(worktree), (repo.resolve(), 'main'))

    def test_removing_linked_worktree_keeps_main_workspace(self):
        repo = self.repo_with_commit('repo')
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        self.runcli('init', str(worktree))
        (repo/'.harness/plans/P01.md').write_text('plan')
        self.git('-C', str(repo), 'worktree', 'remove', str(worktree))
        self.assertEqual((repo/'.harness/plans/P01.md').read_text(), 'plan')

    def test_linked_worktree_with_own_workspace_is_refused(self):
        repo = self.repo_with_commit('repo')
        worktree = self.base/'worktree'
        self.git('-C', str(repo), 'worktree', 'add', '-qb', 'other', str(worktree))
        local = worktree/'.harness/plans/P01.md'; local.parent.mkdir(parents=True); local.write_text('split')
        with self.assertRaisesRegex(cli.Error, 'already has .harness'): self.runcli('init', str(worktree))
        self.assertEqual(local.read_text(), 'split')
        self.assertFalse((repo/'.harness').exists())

    def test_bare_repository_worktree_keeps_local_workspace(self):
        bare = self.base/'bare.git'
        self.git('init', '-q', '--bare', str(bare))
        seed = self.repo_with_commit('seed')
        self.git('-C', str(seed), 'push', '-q', str(bare), 'HEAD:refs/heads/main')
        worktree = self.base/'worktree'
        self.git('-C', str(bare), 'worktree', 'add', '-q', str(worktree), 'main')
        out = io.StringIO()
        with patch('sys.stdout', out): self.runcli('init', str(worktree))
        self.assertIn('Warning: main worktree cannot be determined', out.getvalue())
        current = worktree/'.harness/memory/current.md'
        current.write_text('Keep this memory')
        self.runcli('init', str(worktree))
        self.assertEqual(current.read_text(), 'Keep this memory')

    def test_submodule_linked_worktree_uses_submodule_checkout(self):
        sub = self.repo_with_commit('sub')
        superproject = self.repo_with_commit('super')
        self.git('-C', str(superproject), 'submodule', 'add', '-q', str(sub), 'sm', extra=('-c', 'protocol.file.allow=always'))
        checkout = superproject/'sm'
        worktree = self.base/'sm linked'
        self.git('-C', str(checkout), 'worktree', 'add', '-qb', 'other', str(worktree))
        self.runcli('init', str(worktree))
        self.assertTrue((checkout/'.harness/memory/current.md').is_file())
        self.assertFalse((worktree/'.harness').exists())
        self.assertFalse(any((superproject/'.git/modules').rglob('.harness')))

    def test_separate_git_dir_linked_worktree_keeps_local_workspace(self):
        main = self.base/'main'
        self.git('init', '-q', '--separate-git-dir', str(self.base/'separate.git'), str(main))
        self.git('-C', str(main), 'commit', '--allow-empty', '-qm', 'init')
        worktree = self.base/'worktree'
        self.git('-C', str(main), 'worktree', 'add', '-qb', 'other', str(worktree))
        out = io.StringIO()
        with patch('sys.stdout', out): self.runcli('init', str(worktree))
        self.assertIn('Warning: main worktree cannot be determined', out.getvalue())
        self.assertTrue((worktree/'.harness/memory/current.md').is_file())
        out = io.StringIO()
        with patch('sys.stdout', out): self.runcli('init', str(main))
        self.assertNotIn('Warning', out.getvalue())
        self.assertTrue((main/'.harness/memory/current.md').is_file())
        self.assertFalse((self.base/'separate.git/.harness').exists())

    def test_first_worktree_parsing(self):
        nul = 'worktree /a b/main\0HEAD 1\0branch refs/heads/main\0\0worktree /a b/other\0HEAD 2\0\0'
        self.assertEqual(cli.first_worktree(nul, True), (Path('/a b/main'), False))
        lines = 'worktree /x y/repo.git\nbare\n\nworktree /x y/wt\nHEAD 3\n'
        self.assertEqual(cli.first_worktree(lines, False), (Path('/x y/repo.git'), True))
        with self.assertRaises(cli.Error): cli.first_worktree('', False)

    def test_update_inherits_custom_bin_directory(self):
        self.runcli('install','--tool','codex')
        cli.main(['install','--root',str(self.root),'--tool','codex','--source',str(ROOT),'--yes'])
        self.assertTrue((self.bin/'workflow-harness').exists())

    def test_changed_codex_home_cannot_orphan_managed_files(self):
        self.runcli('install','--tool','codex')
        with patch.dict(os.environ,{'CODEX_HOME':str(self.home/'other codex')}):
            with self.assertRaises(cli.Error):
                self.runcli('install','--tool','codex')
        self.assertFalse((self.home/'other codex').exists())
        self.runcli('uninstall')
        self.assertFalse((self.home/'.codex/AGENTS.md').exists())

    def test_init_unignore_rule_creates_no_private_files(self):
        repo=self.base/'repo';subprocess.run(['git','init','-q',str(repo)],check=True)
        (repo/'.gitignore').write_text('!/.harness/\n!/.harness/**\n')
        exclude=repo/'.git/info/exclude';before=exclude.read_bytes()
        with self.assertRaises(cli.Error):self.runcli('init',str(repo))
        self.assertFalse((repo/'.harness').exists())
        self.assertEqual(exclude.read_bytes(),before)

    def test_packaged_bootstrap_and_installed_launcher(self):
        import shutil
        spec=importlib.util.spec_from_file_location('packager',ROOT/'scripts/package.py')
        packager=importlib.util.module_from_spec(spec);spec.loader.exec_module(packager)
        out=self.base/'distribution';asset=packager.build(out,allow_dirty=True)
        with tarfile.open(asset) as tar:
            names=tar.getnames()
            self.assertEqual(set(names),set(cli.PACKAGE_FILES+['RELEASE.json']))
            self.assertFalse(any('.harness' in name for name in names))
        # Exercise the downloaded standalone shell installer using a curl transport fixture.
        bootstrap=self.base/'downloaded-install.sh';shutil.copy2(ROOT/'install.sh',bootstrap)
        transport=self.base/'transport';transport.mkdir()
        curl=transport/'curl'
        curl.write_text('#!/usr/bin/env python3\nimport os,sys,shutil\nfrom pathlib import Path\na=sys.argv[1:]\nurl=next(x for x in a if x.startswith("https://"))\nshutil.copyfile(Path(os.environ["FIXTURE_ASSETS"])/url.rsplit("/",1)[1],a[a.index("-o")+1])\n')
        curl.chmod(0o755)
        env=dict(os.environ,PATH=str(transport)+os.pathsep+os.environ['PATH'],FIXTURE_ASSETS=str(out))
        result=subprocess.run(['sh',str(bootstrap),'--version',cli.VERSION,'--tool','both','--root',str(self.root),'--bin-dir',str(self.bin),'--yes'],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        installed=self.bin/'workflow-harness'
        result=subprocess.run([str(installed),'status','--root',str(self.root)],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('OK',result.stdout)
        self.runcli('uninstall')

    def run_child(self, *args):
        env = {k: v for k, v in os.environ.items() if k != cli.DELEGATED}
        return subprocess.run([sys.executable, str(ROOT/'lib/harness_cli.py'), *args, '--root', str(self.root),
                               '--bin-dir', str(self.bin)], env=env, capture_output=True, text=True)

    def installed_blocks(self):
        manifest = json.loads((self.root/'manifest.json').read_text(encoding='utf-8'))
        files = [(self.home/'.codex/AGENTS.md').read_text(encoding='utf-8'),
                 (self.home/'.claude/CLAUDE.md').read_text(encoding='utf-8')]
        return manifest, files, [e['block'] for e in manifest['entries'] if e.get('block')]

    def test_update_delegates_to_target_package_installer(self):
        before = real_state()
        self.runcli('install', '--tool', 'both')
        source, version = variant_source(self.base, 'a')
        result = self.run_child('update', '--version', version, '--source', str(source), '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Continuing with the installer from ' + str(source), result.stdout)
        manifest, files, blocks = self.installed_blocks()
        self.assertEqual(manifest['version'], version)
        self.assertEqual(len(blocks), 2)
        for text in files + blocks:
            self.assertIn('(variant a)', text)
        snapshot = [(self.root/'manifest.json').read_bytes()] + [p.read_bytes() for p in (self.home/'.codex/AGENTS.md', self.home/'.claude/CLAUDE.md')]
        source, version = variant_source(self.base, 'b')
        result = self.run_child('update', '--version', version, '--source', str(source), '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Continuing with the installer', result.stdout)
        self.assertEqual([(self.root/'manifest.json').read_bytes()] + [p.read_bytes() for p in (self.home/'.codex/AGENTS.md', self.home/'.claude/CLAUDE.md')], snapshot)
        # Without --version the parent must not judge the package VERSION with its own constant.
        source, version = variant_source(self.base, 'c')
        result = self.run_child('install', '--source', str(source), '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest, files, blocks = self.installed_blocks()
        self.assertEqual(manifest['version'], version)
        self.assertIn('(variant c)', files[0])
        # Downloaded/archived packages: the parent verifies and unpacks, the target installer writes.
        source, version = variant_source(self.base, 'd')
        (source/'RELEASE.json').write_text(json.dumps({'version': version, 'source_commit': 'a'*40,
                                                       'development_build': False}), encoding='utf-8')
        asset = self.base/('workflow-harness-' + version + '.tar.gz')
        with tarfile.open(asset, 'w:gz') as tar:
            for rel in cli.PACKAGE_FILES + ['RELEASE.json']:
                tar.add(source/rel, arcname=rel)
        sums = self.base/'SHA256SUMS'
        sums.write_text(cli.digest(asset.read_bytes()) + '  ' + asset.name + '\n', encoding='utf-8')
        result = self.run_child('update', '--version', version, '--archive', str(asset), '--checksums', str(sums), '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Continuing with the installer', result.stdout)
        manifest, files, blocks = self.installed_blocks()
        self.assertEqual((manifest['version'], manifest['source_commit']), (version, 'a'*40))
        self.assertIn('(variant d)', files[1])
        source, version = variant_source(self.base, 'e', exit_code=7)
        result = self.run_child('update', '--version', version, '--source', str(source), '--yes')
        self.assertEqual(result.returncode, 7, result.stderr)
        source, version = variant_source(self.base, 'f', version_file='v9.9.9')
        result = self.run_child('update', '--version', version, '--source', str(source), '--yes')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Continuing with the installer', result.stdout)
        self.assertIn('Package VERSION does not match requested version', result.stderr)
        self.assertEqual(json.loads((self.root/'manifest.json').read_text(encoding='utf-8'))['version'], cli.VERSION + '-d')
        self.assertEqual(real_state(), before)

    def test_delegate_skips_same_installer_marker_and_missing_code(self):
        source, _ = variant_source(self.base, 'skip')
        with patch.object(cli.subprocess, 'Popen') as popen:
            self.assertIsNone(cli.delegate(['update'], ROOT))
            with patch.dict(os.environ, {cli.DELEGATED: '1'}):
                self.assertIsNone(cli.delegate(['update'], source))
            (source/'lib/harness_cli.py').unlink()
            self.assertIsNone(cli.delegate(['update'], source))
            popen.assert_not_called()

    def test_delegate_arguments_exit_codes_and_interrupt(self):
        source, _ = variant_source(self.base, 'args')
        with patch.object(cli.subprocess, 'Popen') as popen, redirect_stdout(io.StringIO()):
            popen.return_value.wait.return_value = 0
            argv = ['update', '--archive', 'a', '--checksums', 'b', '--source=c', '--sou', 'd', '--version', 'v1.0.0', '--yes']
            self.assertEqual(cli.delegate(argv, source), 0)
            command = popen.call_args[0][0]
            self.assertEqual(command[:2], [sys.executable, str(source/'lib/harness_cli.py')])
            self.assertEqual(command[2:], ['update', '--sou', 'd', '--version', 'v1.0.0', '--yes', '--source', str(source)])
            self.assertEqual(popen.call_args[1]['env'][cli.DELEGATED], '1')
            popen.return_value.wait.return_value = -2
            self.assertEqual(cli.delegate(['update'], source), 130)
            popen.return_value.wait.side_effect = [KeyboardInterrupt, 0]
            with self.assertRaises(KeyboardInterrupt):
                cli.delegate(['update'], source)
            self.assertEqual(popen.return_value.wait.call_count, 4)
        # argparse keeps the last value, so the appended --source wins over an abbreviation.
        parser = cli.argparse.ArgumentParser()
        parser.add_argument('--source')
        self.assertEqual(parser.parse_args(command[3:5] + command[-2:]).source, str(source))

if __name__=='__main__':unittest.main()
