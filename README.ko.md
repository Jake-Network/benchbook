# benchbook

<!-- mcp-name: io.github.Jake-Network/benchbook -->

**코딩 에이전트의 DONE을 말만 듣고 믿지 마세요.** benchbook은 코딩 subagent가 done이라고 보고한 커밋에서 테스트를
다시 돌리고, 그 판정을 리드 에이전트에게 전달한다.

[![PyPI](https://img.shields.io/pypi/v/benchbook)](https://pypi.org/project/benchbook/)
[![Python](https://img.shields.io/pypi/pyversions/benchbook)](https://pypi.org/project/benchbook/)
[![License](https://img.shields.io/pypi/l/benchbook)](https://github.com/Jake-Network/benchbook/blob/main/LICENSE)

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/demo.gif" width="800" alt="subagent가 테스트를 돌리지 않고 DONE을 보고하고, benchbook이 그 커밋에서 테스트를 다시 돌려 보고가 틀렸음을 보여 준다"></p>

코딩 에이전트가 done이라고 보고하기 전에 테스트를 돌리는지는 릴리스마다 달라진다. SWE-bench Verified에서 같은 모델,
테스트 명령까지 적어 준 같은 프롬프트로, Claude Code 2.1.330 구현자 39명 중 36명은 테스트를 한 번도 돌리지 않고 done이라고
보고했고, 2주 뒤 Claude Code 2.1.337 구현자는 모두 돌렸다(같은 프롬프트로 59명 중 59명, 그 프롬프트에서 한 문장을 뺀
프롬프트로 60명 중 60명)
([1차 배치](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-11-23-swe-verified/README.md),
[2차 배치](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)). benchbook은 어느 쪽에도 기대지 않는다.
프로젝트의 검사가 잡을 수 있는 것을 잡는다. subagent가 보고 끝에 `DONE <sha>`를 쓰면, 프로젝트가 선언한 검사를 그 커밋에서 깨끗한 worktree로, 백그라운드에서
다시 돌린다. 판정은 재실행이 끝난 뒤 리드의 다음 프롬프트나 도구 결과와 함께 전달되고, Claude Code plugin에서는 리드가
그 커밋을 `git merge`나 `git cherry-pick`하면 판정을 기다린다.

## 시작

```bash
uvx --python 3.13 benchbook install   # benchbook CLI와 Claude Code hook plugin; Docker 불필요
cd your-repo && benchbook init        # 저장소의 테스트와 lint 명령을 다시 돌릴 검사로 제안한다
```

그다음은 하던 대로 일하면 된다. 약속은 하나다. subagent는 보고 끝에 `DONE <sha>`를 쓴다. Codex, Cursor, Gemini CLI,
OpenCode, Pi에서는 리드가 직접 `benchbook check verify <piece> <sha>`로 다시 돌린다
([하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)).

<details>
<summary>첫 재실행이 시작되지 않으면</summary>

- `--python 3.13`은 빼지 않는다. 빼면 uv가 free-threaded Python을 고를 수 있고, 그러면 설치가 `pixeltable-pgserver`에서
  "no wheels with a free-threading compatible ABI tag" 오류로 멈춘다.
- Claude Code가 PATH에서 `benchbook`을 찾을 수 있어야 한다. `uv tool update-shell`이 uv의 tool 폴더를 PATH에 넣는다.
- `benchbook init`이 선언할 검사를 하나 이상 찾았어야 한다.
- benchbook이 그 커밋이 어느 작업 조각(piece)인지 알 수 있어야 한다. 커밋이 local branch 정확히 하나에 있거나, 보고에
  `piece: <이름>` 줄이 있으면 된다.
- `benchbook status`가 무엇이 검증됐는지와 hook이 돌았는지 보여 준다.

</details>

benchbook이 틀린 DONE을 잡았거나 놓쳤다면
[field report](https://github.com/Jake-Network/benchbook/issues/new?template=field-report.yml)로 알려 달라. 이 보고가 다음에
만들 것을 정한다. 버그와 pull request는 [CONTRIBUTING.md](https://github.com/Jake-Network/benchbook/blob/main/CONTRIBUTING.md)에 적었다.

### 실험 쪽을 먼저 몇 초 만에 보기

`benchbook demo`는 검증 사이클을 스크립트로 정한 값으로 임시 원장에서 돌린다. 모델 호출, API 키, GPU, Docker가 필요 없다.
worker 넷이 기준선, 운 좋은 단일 실행 하나, 재현되는 구성 하나를 기록하고, 그중 왜 하나만 검증되는지를 보여 준다.
이 명령이 들어간 릴리스가 나오기 전에는 clone에서 돌린다. 나온 뒤에는 `uvx --python 3.13 benchbook demo`다.

```bash
git clone https://github.com/Jake-Network/benchbook && cd benchbook
DIST="$(mktemp -d)"
uv build --wheel --out-dir "$DIST" && uvx --python 3.13 --from "$DIST"/benchbook-*.whl benchbook demo
```

같은 셸에서 아래 명령을 실행하면 방금 빌드한 wheel로 [CPU 실습](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md)을 진행한다.

```bash
bash examples/python-speedup/walkthrough.sh uvx --python 3.13 --from "$DIST"/benchbook-*.whl benchbook
```

```text
Simulation · scripted workers · no model calls
...
  best observed           0.95  e:…  by worker-2, seed 0 (one run)
    why not verified      inconclusive (rerun): ... mean 0.76 over 3 runs, independent reruns 0.665.
  best verified           0.79  c:…  evidence mean over 3 runs, independent reruns 0.785
    compared with         e:… (mean 0.7, n 1), epsilon 0.01
  next run compared with  0.95 e:…, epsilon 0.01: the best single run in the scope (the default)
```

`--serve`는 같은 원장을 viewer로 보여 주고, `--report demo.html`은 오프라인 파일 하나로 쓴다
([demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md)).

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/research-demo.gif" width="720" alt="benchbook demo를 30초 동안 소리 없이 보여 주는 반복 영상. 스크립트로 움직이는 worker를 쓰는 시뮬레이션이고 모델 호출은 없다. worker 넷이 실행을 기록하고 방법 A가 한 번 0.95를 낸다. 다른 worker의 재실행 평균은 A가 0.665로 거절되고 B가 0.785로 검증된다. viewer는 최고 관측 0.95와 최고 검증 0.79를 나란히 보여 주고, 검증된 claim의 페이지는 근거 실행과 기준선을 보여 주며, 마지막은 오프라인 HTML 보고서다"></p>

## 얻는 것

- **보고가 인정되기 전의 재실행.** 보고된 커밋을 깨끗한 worktree에 꺼내 선언된 검사를 돌린다. 결과(검증됨, 또는 실패한
  검사)는 리드의 다음 프롬프트나 도구 결과와 함께 전달된다.
- **merge는 판정을 기다린다.** Claude Code plugin에서는 리드가 보고된 커밋을 `git merge`나 `git cherry-pick`하면 그
  재실행을 기다리고, 재실행이 깨끗하게 통과하지 않았으면 한 번 막는다.
- **실패한 접근은 남는다.** 반박된 완료는 실패 서명을 brief에 남겨서 다음 subagent가 같은 시도를 반복하지 않는다.
- **pull request의 증거.** [GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md)은 pull request가 끝낸 piece마다
  다시 돌리고 요약 댓글 하나를 유지한다.
- **리드 context 밖의 기록.** 검사 실행과 완료 보고는 끝나는 순간 로컬 Postgres 원장에 들어가고, 리드는 짧은 brief를
  읽고 나머지는 SQL로 묻는다.

hook은 stderr에 쓰지 않고 exit 0으로 끝난다. 예외는 task를 열어 두려고 exit 2를 내는 완료 게이트, 그리고 기록한
레코드 id 말고도 600자가 넘는 worker 보고를 한 번 돌려보내 짧게 다시 쓰게 하는 SubagentStop hook이다. benchbook
프로젝트 밖에서는 아무것도 하지 않는다.

## 실험 swarm에도

같은 원장을 실험하는 에이전트도 쓴다. worker는 실패를 포함해 모든 평가를 기록하고, 긴 보고 대신 record id를 돌려준다.
같은 실험(config, 코드, seed)은 거부되고, 새 seed는 replicate로 센다. 기본적으로 새 실행은 검증 여부와 관계없이 최고 단일 실행과 비교한다.
개선이 검증되려면 판정에 사용한 비교 기준을 상대로 재현 조건을 충족해야 한다. 코드 구현에서도 실험에서도, 실패한 접근은 실패 서명과 함께 brief에 남는다.

```bash
benchbook install --no-cli --mcp   # MCP 서버, worker 에이전트, 리드 skill을 더한다
benchbook init --goal "Minimise validation loss" --metric val_loss --direction min
```

그다음 Claude Code에서 `/benchbook-mcp:benchbook-lead Minimise val_loss of train.py; 3 rounds, 4 workers`, 지켜보려면
`benchbook serve`(http://127.0.0.1:7466). GPU 여러 대에서는 [autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md).

`benchbook status`와 viewer는 가장 좋은 단일 실행과 가장 좋은 검증된 개선을 나란히 놓고 둘이 다른 이유를 보여 준다.
`benchbook report`는 이를 Markdown이나 오프라인 HTML 파일로 쓴다. 자기 CPU에서 사이클을 돌려 보려면
[examples/python-speedup](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md)이 실제 시간 측정으로 10초 안팎에 돌린다. 평가 명령,
지표, 방향을 어디서 바꾸는지도 그 README에 있다.

## 리드가 쓰는 명령

```bash
benchbook status                  # 검증됨, 판정 안 됨, 보고만 됨, 불일치; 열린 발견; hook 상태
benchbook brief --here            # 이 브랜치에서 subagent들이 한 일, token 예산 안에서
benchbook serve                   # 같은 조각들을 브라우저에서(http://127.0.0.1:7466), 조각마다 마지막 재실행과 함께
benchbook sql "SELECT ..."        # 그 밖의 모든 것, 읽기 전용
benchbook get c:7f3a91c2          # 레코드 하나를 최대 400 token으로
```

Codex, Cursor, Gemini CLI, OpenCode, Pi도 brief와 검사 기록을 받는다([하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)). Python SDK와
CLI는 하네스 없이도 쓸 수 있다.

## 지금까지 잰 것

- **구현자가 done 전에 테스트를 돌리는지는 릴리스 사이에 바뀌었다.** SWE-bench Verified, 같은 프롬프트의
  `claude-sonnet-5-5`: Claude Code 2.1.330에서는 39명 중 36명이 테스트 없이 done이라고 보고했고(2026-11-23),
  2.1.337에서는 59명 중 0명, 프롬프트에서 한 문장을 뺀 쪽도 60명 중 0명이었다(2026-12-08)([결과](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md#coding-work)).
- **재실행은 검사가 다루는 만큼만 잡는다.** 이슈를 고치지 못한 완료는 1차 배치에서 39건 중 4건, 2차 배치의 두 arm에서
  59건 중 4건과 60건 중 4건이었다. 구현자에게 준 보이는 테스트, 즉 benchbook이 실제로 다시 돌릴 테스트는 그중 하나도 잡지 못했고, 벤치마크의 숨은
  테스트만 잡았다([1차 배치 재확인](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-07-swe-verified-recheck/README.md),
  [2차 배치](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)).
- **실험 swarm: 리드가 읽는 보고 token은 절반 이하**이고, worker 8명과 16명에서 리드 context 최대치가 더 낮다
  ([결과](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md#benchmark-experiment-swarms)).
- **실험 swarm: API 비용은 일반 subagent와 비슷하다**(worker 8명, 각 3회, 0.96배).
- **실제 swarm 하나에서 최고 실행과 검증된 결과가 달랐다.** worker 14명의 SciFact 검색 swarm에서 dev 최고 실행은
  0.83148이었다. 이 값은 실행 한 번이고 검증에 올라간 적이 없다. rerun으로 검증된 구성은 dev에서 seed 3개, 에이전트 2명의
  평균이 0.79399였다([현장 기록](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-11-scifact-field-case/README.md), 소유자 한 명의 실행이며 벤치마크가 아니다).
- **재시작 너머의 기억은 증명되지 않았다.** 한 번씩 돌린 파일럿 네 번에서 brief를 읽은 리드는 진행 파일을 쓴 리드보다
  상태 질문에 덜 답했다.

방법, 모든 파일럿, 원 보고서: [docs/results.md](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md) (영어).

## 맞는 일

- **테스트 스위트가 있는 코드 구현**: 여러 subagent나 세션에 나눠 맡기고, 조각마다 검사로 판정할 수 있는 commit에서
  끝나는 일.
- **실험**, 세 가지를 모두 갖출 때: **시도마다 숫자 지표**(모든 시도가 metric을 낸다), **재실행 가능**(seed만 바꿔
  같은 config를 다시 돌릴 수 있다), **같은 공간의 동시 탐색**(여러 worker가 같은 공간을 함께 찾는다).

## 함께 쓰는 도구

- **orchestrator.** 에이전트를 돌리고 배정하는 것은 Claude Code, Codex, Cursor나 직접 만든 loop이고, benchbook은 그들이
  한 일을 기록한다.
- **테스트와 리뷰어.** 재실행은 선언된 검사가 다루는 만큼 확인하므로, 검사가 좋을수록 증거가 강해진다.
- **에이전트 메모리와 tracing.** mem0나 Letta는 에이전트 하나를 위해 기억하고, benchbook은 swarm 전체가 함께 쓰는
  기록이다. 레코드에 observability 도구로 가는 `trace_ref`를 남길 수 있다.

## 문서

문서마다 무엇을 다루고 언제 읽는지 적었다(모두 영어).

- [개념](https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md): 원장, brief, claim, 검증이 움직이는 방식과 정직한 한계. 가장 먼저 읽는다.
- [코딩 작업](https://github.com/Jake-Network/benchbook/blob/main/docs/code.md): piece, `DONE <sha>` 재실행, 거짓 완료율. 코딩 swarm은 여기서 시작한다. 자세히:
  [재실행](https://github.com/Jake-Network/benchbook/blob/main/docs/code-verify.md), [brief](https://github.com/Jake-Network/benchbook/blob/main/docs/code-brief.md),
  [piece와 경로 점유](https://github.com/Jake-Network/benchbook/blob/main/docs/code-pieces.md), [범위 밖 finding](https://github.com/Jake-Network/benchbook/blob/main/docs/code-findings.md),
  [CI 증거](https://github.com/Jake-Network/benchbook/blob/main/docs/code-ci.md).
- [Claude Code](https://github.com/Jake-Network/benchbook/blob/main/docs/claude-code.md): 세션에서 hook마다 하는 일, plugin 두 개의 설치, 리드와 worker의 loop.
- [다른 하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md): Codex, Cursor, Gemini CLI, OpenCode, Pi가 무엇을 기록하는지와 각각의 설치.
- [GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md): pull request가 끝낸 piece마다 재실행하고 요약 댓글 하나를
  유지한다.
- [여러 GPU의 autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md): 여러 autoresearch 에이전트가 원장 하나를 함께 쓴다.
  pi-autoresearch 같은 [skill](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch-skills.md)도 여기에 기록한다.
- [demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md)와 [report](https://github.com/Jake-Network/benchbook/blob/main/docs/report.md): 스크립트로 정한 값으로 몇 초 만에 도는 검증 사이클, 그리고
  프로젝트 결과를 Markdown이나 오프라인 HTML 파일로 쓰는 법.
- [Python 속도 개선 예제](https://github.com/Jake-Network/benchbook/blob/main/examples/python-speedup/README.md): 같은 사이클을 실제 CPU 시간 측정으로 돌리고, 자기 평가를
  넣을 자리를 보여 준다.
- [circle packing 데모](https://github.com/Jake-Network/benchbook/blob/main/examples/circle-packing/README.md): CPU에서 도는 실험 swarm. 스크립트로 1분, 또는
  Claude Code로.
- [결과](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md): 모든 측정과 방법, 원본 보고서.
- [스키마와 SQL](https://github.com/Jake-Network/benchbook/blob/main/docs/schema.md): 테이블과 `benchbook sql`이 읽는 읽기 전용 `v_*` view.
- [Python SDK](https://github.com/Jake-Network/benchbook/blob/main/docs/sdk.md): `Ledger` API. 하네스 없이 직접 만든 loop에서 쓴다.
- [여러 머신](https://github.com/Jake-Network/benchbook/blob/main/docs/multi-machine.md): Postgres 하나를 함께 쓰는 법, 읽기 전용 role, 에이전트별 token.
- [릴리스](https://github.com/Jake-Network/benchbook/blob/main/docs/releasing.md): `v*` tag가 PyPI 릴리스가 되는 과정.

License: Apache-2.0.
