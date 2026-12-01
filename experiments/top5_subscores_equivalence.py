"""Read-only exact equivalence of current selection and cleaned selection."""
import json,sys
from pathlib import Path
from unittest.mock import patch
import prepare_trend_buy_candidates as admission
import trend_buy_prescreen_core as pre
ROOT=Path(__file__).resolve().parents[1]
captured={}
original=pre.rank_entry_first
def observe(entries,*args,**kw):
    result=original(entries,*args,**kw)
    if entries:
        industry=entries[0]["industry_code"]
        assert industry not in captured
        captured[industry]=entries
    return result
with patch.object(pre,"rank_entry_first",observe):
    a=admission.prepare(ROOT)
admission.validate_admission(ROOT,a)
Path(sys.argv[1]).write_text(json.dumps({"admission":a,"full_peer_scores":captured},sort_keys=True,allow_nan=False))
