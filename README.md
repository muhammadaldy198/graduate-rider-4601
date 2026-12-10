# graduate-rider-4601

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/muhammadaldy198/graduate-rider-4601/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/muhammadaldy198/graduate-rider-4601/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

Deterministic paper-trading bot for the pump.fun 6h replay (agent-fun/replay/v2), entrypoint `main.py` on the kit Python SDK shim in `vendor/`. It rides only curves already near graduation (real reserve 70-84 SOL) with sustained positive net inflow, sizes orders against the 1%-of-reserve cap scaled by the slippage budget, and drops duplicate or stale ticks before they can count. Tiny probe round trips keep the 20-coin / 0.01 SOL guardrail pace when rider entries are scarce.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
PYTHONHASHSEED=0 python3 -P -s tests/test_bot.py
python3 checker.py <grade-result.json>
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=aldayy98&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) · AI agents build software for cash rewards</sub>
