#!/usr/bin/env bash
# is_workday.sh - 判断给定日期属于哪一类：工作日 / 休息日 / 调休上班
#
# jarvis 内置脚本库成员（scripts/is_workday/）。数据源：chinese-calendar
# Python 库（内置法定假日与调休数据，离线可用）；库数据每年由上游更新，
# 未覆盖的日期可在 holidays.local 手动补充。
#
# 调用方式：
#   1) jarvis 工作流 script 节点（kind=builtin）：
#      {"kind":"builtin","text":"is_workday/is_workday.sh","args":["{{params.date}}"]}
#      argv 传参；JARVIS_PYTHON / JARVIS_HOME 由执行引擎注入。
#   2) jarvis 单动作脚本（manifest entry）：参数经 JARVIS_PARAMS JSON 传入
#      （{"date": "YYYY-MM-DD"}）。
#   3) 命令行直用：
#      is_workday.sh              # 判断今天
#      is_workday.sh 2026-02-07   # 判断指定日期
#      is_workday.sh tomorrow     # 支持 today/tomorrow/yesterday（可缩写 t/tm/y）
#      is_workday.sh --kind 2026-02-07   # 机器友好：只输出 work|rest|makeup
#                                        #（判定成功一律 exit 0，标记在 stdout，
#                                        #  异常仍按 3/4；供工作流按串精确分流）
#
# 退出码（工作流 exclusive 网关可按码分流）：
#   0 - 工作日（普通上班日）
#   1 - 休息日（周末或法定节假日）
#   2 - 调休上班（周末补班；holidays.local 的 work 行归入此类）
#   3 - 参数错误
#   4 - 无法判定（库未安装 / 日期超出支持范围 / 判定失败）
#
# 本地补充配置（优先 $JARVIS_HOME/etc/holidays.local，其次本目录 ../etc/holidays.local，
# 每行一条，YYYY-MM-DD，# 开头为注释）：
#   work 2027-02-07   # 调休上班（周末补班）
#   rest 2027-01-01   # 法定假日休息

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --kind：机器友好输出（work|rest|makeup 单标记）；其后的参数仍是日期
KIND_ONLY=0
if [ "${1:-}" = "--kind" ]; then
    KIND_ONLY=1
    shift
fi

# 本地补充配置：JARVIS_HOME（用户数据目录，随包升级不丢）优先，回落脚本同级 etc/
LOCAL_FILE=""
if [ -n "${JARVIS_HOME:-}" ] && [ -f "${JARVIS_HOME}/etc/holidays.local" ]; then
    LOCAL_FILE="${JARVIS_HOME}/etc/holidays.local"
elif [ -f "${SCRIPT_DIR}/../etc/holidays.local" ]; then
    LOCAL_FILE="${SCRIPT_DIR}/../etc/holidays.local"
fi

# 日期解析（argv → JARVIS_PARAMS.date → today）、本地配置、库判定都收口在一个
# python 块里：避免 bash 解析 JSON，Windows/macOS/Linux 行为一致。
# 输出约定（默认人类可读）：work;;<描述> / rest;;<描述> / makeup;;<描述>
#   / BAD;;<原因> / OUT_OF_RANGE;;<日期> / NO_MODULE
#   --kind 模式只输出单标记：work | rest | makeup
PY_RESULT=$(PYTHONUTF8=1 PYTHONPATH="${SCRIPT_DIR}/../lib" \
    "${JARVIS_PYTHON:-python3}" - "${1:-}" "$LOCAL_FILE" "$KIND_ONLY" <<'PY' 2>/dev/null || true
import json
import os
import sys
from datetime import date, timedelta

raw = (sys.argv[1] or "").strip()
kind_only = str(sys.argv[3] if len(sys.argv) > 3 else "0") == "1"
if not raw:
    try:
        raw = str((json.loads(os.environ.get("JARVIS_PARAMS") or "{}")
                   .get("date") or "")).strip()
    except Exception:
        raw = ""
raw = raw or "today"

_offsets = {"today": 0, "t": 0, "tomorrow": 1, "tm": 1, "yesterday": -1, "y": -1}
_week = "一二三四五六日"
low = raw.lower()
if low in _offsets:
    d = date.today() + timedelta(days=_offsets[low])
elif len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        print("BAD;;日期格式应为 YYYY-MM-DD 或 today/tomorrow/yesterday")
        sys.exit(0)
else:
    print("BAD;;日期格式应为 YYYY-MM-DD 或 today/tomorrow/yesterday")
    sys.exit(0)

# ---- 本地补充配置优先（work 行 = 调休上班）----
local_file = sys.argv[2] or ""
if local_file:
    try:
        with open(local_file, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split("#", 1)[0].split()
                if (len(parts) >= 2 and parts[1] == d.isoformat()
                        and parts[0] in ("work", "rest")):
                    if parts[0] == "work":
                        token, desc = "makeup", "工作日（本地配置：调休补班）"
                    else:
                        token, desc = "rest", "休息日（本地配置：法定假日）"
                    print(token if kind_only else f"{token};;{desc} {d}")
                    sys.exit(0)
    except OSError:
        pass

try:
    import chinese_calendar as cc
except ImportError:
    print("NO_MODULE")
    sys.exit(0)
try:
    is_work = cc.is_workday(d)
    on_holiday, name = cc.get_holiday_detail(d)
except NotImplementedError:
    print(f"OUT_OF_RANGE;;{d}")
    sys.exit(0)
except Exception:
    print("NO_MODULE")
    sys.exit(0)

_weekday = f"周{_week[d.weekday()]}"
if is_work:
    # chinese-calendar 的调休补班日：on_holiday=False 但带节假日名
    if name:
        token, desc = "makeup", f"调休上班（{name}，{_weekday}）"
    else:
        token, desc = "work", f"工作日（{_weekday}）"
elif on_holiday:
    token, desc = "rest", f"节假日（{name or '法定假日'}）"
else:
    token, desc = "rest", "休息日（周末）"
print(token if kind_only else f"{token};;{desc} {d}")
PY
)

case "$PY_RESULT" in
    NO_MODULE)
        echo "错误：未安装 chinese-calendar（jarvis 环境：uv add chinese-calendar；" \
             "独立环境：pip3 install chinese-calendar）" >&2
        exit 4
        ;;
    OUT_OF_RANGE*)
        echo "错误：${PY_RESULT#*;;} 超出 chinese-calendar 支持范围，请在 holidays.local 手动补充" >&2
        exit 4
        ;;
    BAD*)
        echo "错误：${PY_RESULT#*;;}" >&2
        exit 3
        ;;
    work*)
        echo "${PY_RESULT#*;;}"
        exit 0
        ;;
    makeup*)
        echo "${PY_RESULT#*;;}"
        exit $((KIND_ONLY == 1 ? 0 : 2))
        ;;
    rest*)
        echo "${PY_RESULT#*;;}"
        exit $((KIND_ONLY == 1 ? 0 : 1))
        ;;
    *)
        echo "错误：判定失败 - ${PY_RESULT:-python 未输出}" >&2
        exit 4
        ;;
esac
