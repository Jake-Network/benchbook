# benchbook: 에이전트 swarm을 위한 Postgres 원장

[![PyPI](https://img.shields.io/pypi/v/benchbook)](https://pypi.org/project/benchbook/)
[![Python](https://img.shields.io/pypi/pyversions/benchbook)](https://pypi.org/project/benchbook/)
[![License](https://img.shields.io/pypi/l/benchbook)](https://github.com/Jake-Network/benchbook/blob/main/LICENSE)

subagent의 결과는 리드 에이전트의 context가 아니라 데이터베이스로 가고, subagent의 "done"은 믿기 전에 다시 실행해
확인한다. SWE-bench Verified에서 Claude Code가 done이라고 보고한 완료 39건 중 7건(17.9%)이 다시 실행하면 benchmark
테스트에 실패했다.

**benchbook은 subagent가 done이라고 보고한 커밋을 깨끗한 worktree에서 다시 실행해 확인한 뒤에야 완료로 센다. Claude
Code plugin에서는 저절로, 다른 하네스에서는 `benchbook check verify`로 한다. agent가 기록한 실험과 hook이 본 검사
실행, 완료 보고는 Postgres 원장 한곳에 남고, 리드는 subagent의 보고 대신 SQL로 꺼내 읽는다.**

수십 개의 subagent에게 일을 나눠 주는 리드 에이전트는 모든 결과를 자연어 텍스트로 돌려받는다. worker가 많아지면 그
보고가 context window를 채우고, 다음 compaction이나 세션에서 그 내용은 사라진다. benchbook은 저장소 옆에 원장을 둔다.
worker는 실험, 검사 실행, 완료 보고를 끝나는 즉시 기록하고 record id만 돌려주며, 리드는 필요한 것을 원장에서 꺼내 쓴다.

## 시작

```bash
uv tool install --python 3.13 benchbook   # Docker 불필요
benchbook install --no-cli --mcp   # Claude Code plugin: hook, MCP 서버, worker 에이전트
```

`--python 3.13`은 빼지 않는다. 빼면 uv가 free-threaded Python을 고를 수 있고, 그러면 설치가 `pixeltable-pgserver`에서
"no wheels with a free-threading compatible ABI tag" 오류로 멈춘다.

**코딩 swarm.** `cd your-repo && benchbook init`은 저장소의 테스트와 lint 명령을 검사로 제안한다. 그다음은 하던 대로
일하면 되고, 약속은 하나다. 구현자는 보고 끝에 `DONE <sha>`를 쓴다.

**실험 swarm.** `benchbook init --goal "Minimise validation loss" --metric val_loss --direction min` 다음 Claude
Code에서 `/benchbook-mcp:benchbook-lead Minimise val_loss of train.py; 3 rounds, 4 workers`, 지켜보려면
`benchbook serve`(http://127.0.0.1:7466).

## 얻는 것

- **결과는 원장에, context에는 id만.** worker는 실패를 포함해 모든 실행을 기록하고 record id가 담긴 짧은 요약만
  돌려준다. 리드는 예산이 정해진 brief(최고 결과, 남은 일, 반복하지 말 것)를 읽고 필요할 때 SQL로 자세히 묻는다.
- **잃는 것이 없다.** worker가 기록한 평가와 hook이 읽을 수 있는 선언된 검사의 실행은 끝나는 순간 한 행이 된다. 규칙을
  무시한 subagent의 보고도 hook이 잡아 둔다.
- **반복하지 않는다.** 같은 실험(config, 코드, seed)은 거절되고 seed만 다르면 replicate로 센다. 실패한 접근은 실험에서도
  코드 구현에서도 실패 signature와 함께 brief에 남는다.
- **세션과 compaction 너머**(실험 단계): 새 세션이나 compaction 뒤의 세션은 누군가의 기억이 아니라 brief에서 시작한다.
- **결과는 쌓아 올리기 전에 확인한다.** 실험 결과는 다른 에이전트가 재현한 뒤에야 기준이 되고, worker의 `DONE <sha>`는
  그 commit의 깨끗한 worktree에서 다시 돌린다([코딩 작업](https://github.com/Jake-Network/benchbook/blob/main/docs/code.md)). 이 보장은
  실수를 잡는다. 데이터베이스를 함께 쓸 때는 에이전트별 token이 각 기록을 그 에이전트에 묶는다([정직한 한계](https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md#honest-limits)).

hook은 stderr에 쓰지 않고 0으로 끝난다. 예외는 task를 열어 두려고 2로 끝나는 완료 게이트, 그리고 자기가 쓴
record를 인용하면서 id를 빼고도 600자가 넘는 worker 보고를 한 번 돌려보내 짧게 다시 쓰게 하는 SubagentStop hook이다.
benchbook 프로젝트 밖에서는 아무것도 하지 않는다.

## 리드가 쓰는 명령

```bash
benchbook brief --here            # 이 브랜치에서 swarm이 한 일, token 예산 안에서
benchbook status                  # 검증됨, 판정 안 됨, 보고만 됨, 불일치; 열린 발견; hook 상태
benchbook sql "SELECT ..."        # 그 밖의 모든 것, 읽기 전용
benchbook get c:7f3a91c2          # 레코드 하나를 최대 400 token으로
```

[GitHub Action](https://github.com/Jake-Network/benchbook/blob/main/integrations/github-action/README.md)은 pull request가 완료한 조각마다 다시 돌린다. Codex, Cursor,
Gemini CLI, OpenCode, Pi도 brief와 검사 기록을 받는다([하네스](https://github.com/Jake-Network/benchbook/blob/main/docs/harnesses.md)). Python SDK와 CLI는 하네스 없이도
쓸 수 있다.

## 지금까지 잰 것

- **리드 context 최대치가 더 낮고, 리드가 읽는 보고 token은 절반 이하다.** worker 8명과 16명의 circle packing: 리드
  context 최대치는 benchbook이 40.2k, 58.5k, 일반 subagent가 47.9k, 88.0k였고, 리드에게 간 보고 token은 7.0k, 14.1k 대
  15.7k, 32.0k였다. 그보다 큰 swarm은 아직 같은 조건으로 재지 않았다(결과 문서의 "Fan-in after the lead-context changes").
- **API 비용은 일반 subagent와 비슷하다.** worker 8명의 circle packing, 각 3회: 평가마다 확인, 실행, 기록을 Bash 한 번으로
  하면서 한 번에 USD 1.11 대 1.16이었다(0.96배, 범위가 겹친다). 양쪽 모두 잃은 결과가 없었고, 중복 평가 비율도
  비슷했다(32.6% 대 31.3%). model call은 benchbook이 약 두 배이고 대부분 cache read다(결과 문서의 "A against C after
  one-call recording").
- **재시작 너머의 기억은 증명되지 않았다.** 한 번씩 돌린 파일럿 네 번에서 brief를 읽은 리드는 진행 파일을 쓴 리드보다
  상태 질문에 덜 답했다. compaction까지 간 파일럿은 없다.
- **worker의 "완료"는 확인이 필요하다.** SWE-bench Verified에서 Claude Code가 완료라고 보고한 39개 중 7개가 재실행에서
  벤치마크 테스트를 통과하지 못했다(17.9%, 95% CI 9.0%~32.7%).

방법, 모든 파일럿, 원 보고서: [docs/results.md](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md) (영어).

## 맞는 일

- **테스트 스위트가 있는 코딩 작업**: 여러 에이전트나 세션에 나눠 맡기고, 조각마다 검사로 판정할 수 있는 commit에서
  끝나는 일.
- **실험**, 세 가지를 모두 갖출 때: **시도마다 숫자 지표**(모든 시도가 metric을 낸다), **재실행 가능**(seed만 바꿔
  같은 config를 다시 돌릴 수 있다), **같은 공간의 동시 탐색**(여러 worker가 같은 공간을 함께 찾는다). GPU 여러 대에서는
  [autoresearch](https://github.com/Jake-Network/benchbook/blob/main/docs/autoresearch.md).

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
- [circle packing 데모](https://github.com/Jake-Network/benchbook/blob/main/examples/circle-packing/README.md): CPU에서 도는 실험 swarm. 스크립트로 1분, 또는
  Claude Code로.
- [결과](https://github.com/Jake-Network/benchbook/blob/main/docs/results.md): 모든 측정과 방법, 원본 보고서.
- [스키마와 SQL](https://github.com/Jake-Network/benchbook/blob/main/docs/schema.md): 테이블과 `benchbook sql`이 읽는 읽기 전용 `v_*` view.
- [Python SDK](https://github.com/Jake-Network/benchbook/blob/main/docs/sdk.md): `Ledger` API. 하네스 없이 직접 만든 loop에서 쓴다.
- [여러 머신](https://github.com/Jake-Network/benchbook/blob/main/docs/multi-machine.md): Postgres 하나를 함께 쓰는 법, 읽기 전용 role, 에이전트별 token.
- [릴리스](https://github.com/Jake-Network/benchbook/blob/main/docs/releasing.md): `v*` tag가 PyPI 릴리스가 되는 과정.

License: Apache-2.0.