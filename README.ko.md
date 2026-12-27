# benchbook

<!-- mcp-name: io.github.Jake-Network/benchbook -->

**코딩 subagent가 DONE이라고 한다. benchbook이 확인한다.**

subagent가 보고 끝에 `DONE <sha>`를 쓰면, benchbook은 바로 그 커밋에서 테스트를 깨끗한 worktree로 다시 돌리고, 판정을
리드 에이전트에게 전하고, 리드가 그 커밋을 merge하면 판정을 기다리게 한다. Docker도, API 키도, 새 작업 방식도 필요 없다.

[![PyPI](https://img.shields.io/pypi/v/benchbook)](https://pypi.org/project/benchbook/)
[![Python](https://img.shields.io/pypi/pyversions/benchbook)](https://pypi.org/project/benchbook/)
[![License](https://img.shields.io/pypi/l/benchbook)](https://github.com/Jake-Network/benchbook/blob/main/LICENSE)

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/demo.gif" width="800" alt="subagent가 테스트를 돌리지 않고 DONE을 보고하고, benchbook이 그 커밋에서 테스트를 다시 돌려 보고가 틀렸음을 보여 준다"></p>

```bash
uvx benchbook install            # CLI와 Claude Code hook
cd your-repo && benchbook init   # 테스트와 lint 명령을 다시 돌릴 검사로 선언한다
```

설정은 이게 전부다. Python 3.11 이상이면 되고, 없으면 uv가 받아 온다.

## 재실행이 보여 주는 것

```text
  Changed mul() in calc.py. Everything works.
  DONE bf3758179cb11175132df495459b576d0521fc89

$ benchbook check verify feature bf3758179cb1
verify feature at bf3758179cb1 (base main, merge-base 39fc024ec866)
  check  result      time
  unit   fail        1.2s  failing: tests.test_calc::test_mul_zero (AssertionError)
checks 0/1 passed
```

"Everything works"는 사실이 아니었고, 리드는 그걸 merge한 뒤가 아니라 merge하기 전에 안다. Claude Code에서는 hook이 이
재실행을 알아서 시작한다. 판정은 리드의 다음 프롬프트나 도구 결과와 함께 한 줄(`benchbook: feature bf37581: re-run failed
...`)로 오고, 리드가 그 커밋을 `git merge`하면 막힌다. 다른 하네스에서는 리드가 `benchbook check verify`를 돌려 이 표를
읽는다.

## 왜

에이전트가 done이라고 하기 전에 테스트를 돌리는지는 당신이 정할 수 있는 일이 아니다. 같은 모델, 테스트 명령까지 적은 같은
프롬프트, SWE-bench Verified에서 Claude Code 2.1.330 구현자는 **39명 중 36명**이 테스트를 한 번도 돌리지 않고 done이라고
보고했다. 2주 뒤 2.1.337에서는 한 명도 그러지 않았다
([1차 배치](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-11-23-swe-verified/README.md),
[2차 배치](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-08-false-done-v2/README.md)).
benchbook이 있으면 어느 릴리스를 쓰는지가 상관없어진다. DONE은 그 커밋에서 검사가 통과해야 인정된다.

## 동작 방식

1. subagent가 `DONE <sha>`로 끝낸다.
2. hook이 선언된 검사의 재실행을 `<sha>`에 대해, 깨끗한 worktree에서, 백그라운드로 건다.
3. 판정은 리드의 다음 프롬프트나 도구 결과와 함께 도착한다.
4. 리드가 그 커밋을 `git merge`나 `git cherry-pick`하면 판정을 기다리고, 깨끗한 통과가 아니면 한 번 막는다.
5. 실패한 시도는 실패 서명을 brief에 남겨서 다음 subagent가 같은 시도를 반복하지 않는다.

모든 실행은 스스로 뜨는 로컬 Postgres 원장에 들어간다. 리드는 긴 보고 대신 짧은 brief를 읽고, 나머지는 SQL로 묻는다.

## 이 글을 읽는 에이전트에게

사용자가 코딩 작업을 여러 subagent나 세션에 나눠 맡기고 프로젝트에 테스트가 있으면 benchbook이 맞다. 설정 명령 두 줄
다음의 약속은 이렇다.

- **subagent**는 보고 끝에 `DONE <sha>`를 쓴다. 커밋이 local branch 둘 이상에 있으면 `piece: <이름>` 줄을 더한다.
- **리드**는 판정이 오면 읽고, 재실행이 실패한 커밋은 merge하지 않는다.
- **조각이 여럿이면** 리드가 `benchbook plan add`로 한 번 적어 둔다. 그 뒤로는 `benchbook plan`이 시작할 수 있는 조각,
  리드가 봐야 할 조각, merge할 수 있는 조각을 알려 준다. 새 세션에서도 같다
  ([계획](https://github.com/Jake-Network/benchbook/blob/main/docs/code-plan.md), 영어).
- **찾아볼 때:** `benchbook status`(무엇이 검증됐는지, 열린 발견, hook 상태), `benchbook brief --here`(이 브랜치에서
  subagent들이 한 일, token 예산 안에서), `benchbook get <id>`(레코드 하나를 최대 400 token으로), `benchbook sql
  "SELECT ..."`(읽기 전용).
- **설치해 둬도 안전하다:** hook은 exit 0으로 끝나고 stderr에 쓰지 않으며 benchbook 프로젝트 밖에서는 아무것도 하지
  않는다. 예외는 task를 열어 두려고 exit 2를 내는 완료 게이트 하나다.

Codex, Cursor, Gemini CLI, OpenCode, Pi에서는 리드가 직접 `benchbook check verify <piece> <sha>`로 다시 돌린다
([하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)).
[GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md)은 pull request가
끝낸 piece마다 같은 일을 한다.

## 잰 것

- **done 전에 테스트를 돌리는지는 릴리스마다 크게 바뀐다:** 한 릴리스에서는 39명 중 36명이 테스트를 건너뛰었고, 다음
  릴리스에서는 59명 중 0명이었다(위).
- **재실행은 검사가 다루는 만큼만 잡는다.** 이슈를 고치지 못한 완료는 1차 배치에서 39건 중 4건, 2차 배치에서 59건 중 4건과
  60건 중 4건이었다. 구현자에게 준 보이는 테스트는 그중 하나도 잡지 못했고, 벤치마크의 숨은 테스트만 잡았다. 검사가 좋을수록
  판정이 강해진다.
- **실험 swarm:** 리드가 읽는 보고 token은 절반 이하이고, API 비용은 거의 같다(worker 8명에서 0.96배).
- **증명되지 않은 것:** 재시작 너머의 기억. 한 번씩 돌린 파일럿 네 번에서 brief를 읽은 리드는 진행 파일을 쓴 리드보다
  못했다.

방법과 원 보고서: [docs/results.md](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md) (영어).

## 실험 swarm에도

코드 구현에 쓰는 원장을 실험하는 에이전트도 쓴다. 실패를 포함해 모든 평가가 기록된다. 같은 config와 seed는 거부되고, 새
seed는 replicate로 세며, 결과는 다른 에이전트의 재실행이 기준선을 넘을 때만 검증된다. 새 실행은 운 좋은 단일 실행이 아니라
가장 좋은 검증된 결과와 비교한다.

```bash
uvx benchbook demo   # 스크립트로 정한 값으로 몇 초 만에 도는 검증 사이클; 모델 호출 없음
```

<p align="center"><img src="https://raw.githubusercontent.com/Jake-Network/benchbook/main/docs/assets/research-demo.gif" width="720" alt="benchbook demo를 24초 동안 소리 없이 보여 주는 반복 영상. 스크립트로 움직이는 worker를 쓰는 시뮬레이션이고 모델 호출은 없다. worker 넷이 실행을 기록하고 방법 A가 한 번 0.95를 낸다. 다른 worker의 재실행 평균은 A가 0.665로 거절되고 B가 0.785로 검증된다. viewer는 최고 관측 0.95와 최고 검증 0.79를 나란히 보여 주고, 검증된 claim의 페이지는 근거 실행과 기준선을 보여 준다"></p>

worker 14명이 돈 실제 SciFact 검색 swarm에서 최고 단일 실행은 0.831이었고, 에이전트 2명이 seed 3개로 다시 돌려 버틴 구성은
0.794였다([현장 기록](https://github.com/Jake-Network/benchbook/blob/main/bench/results/2026-12-11-scifact-field-case/README.md),
소유자 한 명의 실행이며 벤치마크가 아니다). 시작하려면:

```bash
benchbook install --no-cli --mcp   # MCP 서버, worker 에이전트, 리드 skill
benchbook init --goal "Minimise validation loss" --metric val_loss --direction min
```

그다음 Claude Code에서 `/benchbook-mcp:benchbook-lead Minimise val_loss of train.py; 3 rounds, 4 workers`. GPU 여러
대에서는 [autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md).

## 맞는 일

- **테스트 스위트가 있는 코드 구현**: 여러 subagent나 세션에 나눠 맡기고, 조각마다 검사로 판정할 수 있는 커밋에서 끝나는 일.
- **실험**, 세 가지를 모두 갖출 때: **시도마다 숫자 지표**, **재실행 가능**(seed만 바뀐다), 여러 worker가 함께 하는
  **같은 공간의 동시 탐색**.

## 함께 쓰는 도구

에이전트를 돌리는 것은 orchestrator(Claude Code, Codex, Cursor나 직접 만든 loop)이고, 재실행이 무엇을 잡을지는 테스트가
정한다. mem0나 Letta는 에이전트 하나를 위해 기억하고 benchbook은 swarm이 함께 쓰는 기록이며, 레코드에 tracing 도구로 가는
`trace_ref`를 남길 수 있다.

<details>
<summary>첫 재실행이 시작되지 않으면</summary>

- `benchbook status`가 무엇이 검증됐는지와 hook이 돌았는지 보여 준다.
- Claude Code가 PATH에서 `benchbook`을 찾아야 한다. `uv tool update-shell`이 uv의 tool 폴더를 PATH에 넣는다.
- `benchbook init`이 검사를 하나 이상 선언했어야 한다.
- benchbook이 그 커밋이 어느 piece인지 알아야 한다. 커밋이 local branch 정확히 하나에 있거나, 보고에 `piece: <이름>` 줄이
  있으면 된다.
- 설치가 `pixeltable-pgserver`에서 "no wheels with a free-threading compatible ABI tag"로 멈추면 free-threaded Python
  (3.14t)으로 돈 것이다. embedded Postgres는 그 빌드를 내지 않는다. 일반 Python을 지정한다:
  `uvx --python 3.13 benchbook install`.

</details>

## 문서

모두 영어:
[개념](https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md)(먼저 읽는다) ·
[코딩 작업](https://github.com/Jake-Network/benchbook/blob/main/docs/code.md) ·
[Claude Code](https://github.com/Jake-Network/benchbook/blob/main/docs/claude-code.md) ·
[다른 하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md) ·
[GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md) ·
[autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md) ·
[demo](https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md) ·
[결과](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md) ·
[스키마와 SQL](https://github.com/Jake-Network/benchbook/blob/main/docs/schema.md) ·
[Python SDK](https://github.com/Jake-Network/benchbook/blob/main/docs/sdk.md) ·
[여러 머신](https://github.com/Jake-Network/benchbook/blob/main/docs/multi-machine.md)

benchbook이 틀린 DONE을 잡았거나 놓쳤다면
[field report](https://github.com/Jake-Network/benchbook/issues/new?template=field-report.yml)로 알려 달라. 이 보고가
다음에 만들 것을 정한다. 버그와 pull request는 [CONTRIBUTING.md](https://github.com/Jake-Network/benchbook/blob/main/CONTRIBUTING.md).

License: Apache-2.0.
