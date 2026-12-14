Human Bottleneck — Workflow Harness v0.2.3 릴리스입니다.

- 프로젝트 계획과 메모리를 주 worktree의 `.harness/` 하나에 둡니다. linked worktree나 하위 폴더에서 `init`해도 주 worktree에 만들고, 같은 저장소의 worktree들이 같은 기록을 씁니다. linked worktree를 지워도 기록은 남습니다.
  - 주 worktree를 확정할 수 없는 배치(bare 저장소, git 디렉터리를 따로 둔 저장소의 linked worktree)에서는 이전처럼 현재 worktree에 만들고, 공유되지 않으며 worktree를 지우면 함께 지워질 수 있다고 경고합니다.
  - 이미 자기 `.harness/`가 있는 linked worktree에서는 합치지 않고 멈춥니다. `init <저장소> --dry-run`으로 아무것도 바꾸지 않고 위치를 확인할 수 있습니다.
- 공통 규칙의 "저장소 지침"에 사용자·조직의 전역 지침이 저장소의 표지 파일이나 조건으로 켜는 작업 흐름도 포함합니다. 그런 흐름의 PR 전 리뷰가 있으면 그 리뷰가 결과 검토를 대신하며, 재리뷰 여부와 횟수 상한도 그 흐름을 따릅니다. 상한까지 리뷰한 뒤에도 남는 지적은 사용자에게 묻습니다.
- 작업 중 원인이 다른 문제를 찾으면 지금 계획에 섞지 않고, 흐름이 정한 티켓이나 새 계획에 연결합니다.
- 저장소 지침 탐색 목록을 고쳤습니다. Codex는 `AGENTS.md`, Claude Code는 `CLAUDE.md`와 `.claude/CLAUDE.md`를 확인합니다.
- 개인 지침의 관리 블록 문구가 주 worktree 기준으로 바뀝니다. 업데이트는 이전 블록을 지우고 새 블록을 파일 끝에 붙이며, 블록 밖 내용은 바꾸지 않습니다.

설치 인터페이스와 Windows/macOS 지원 범위는 이전 버전과 같습니다. Python 3.9 이상이 필요하며 자산은 install.sh, install.ps1, 버전 고정 tar.gz 패키지, SHA256SUMS입니다. 업데이트는 기존 도구 선택과 개인 설정을 보존하며 Codex·Claude 앱 자체의 버전은 바꾸지 않습니다. 설치와 업데이트 방법은 README와 docs/installation.md를 참고하세요.

업데이트 후 새 Codex/Claude Code 세션에서 새 공통 규칙과 검토자 기준을 확인하세요. 실제 새 세션 로딩과 규칙 준수 효과는 설치 파일 검증과 별도로 확인해야 합니다. Linux·WSL은 지원 범위 밖입니다.
