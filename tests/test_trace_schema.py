import json
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.eval.fake_trace import write_fake_trace
from coding_harness.eval.loader import load_task

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "docs" / "trace.schema.json").read_text(encoding="utf-8"))
PATCH = """\
diff --git a/src/parser.py b/src/parser.py
--- a/src/parser.py
+++ b/src/parser.py
@@ -1,1 +1,1 @@
-old
+new
"""


def test_fake_trace_matches_schema() -> None:
    task = load_task(ROOT / "docs" / "fixtures" / "tasks" / "py-bugfix-0007")
    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp) / "repo"
        (workspace / "src").mkdir(parents=True)
        (workspace / "src" / "parser.py").write_text("old\n", encoding="utf-8")
        trace_path = write_fake_trace(
            task=task,
            agent="reference",
            workspace=workspace,
            patch_text=PATCH,
            answer="done",
            trace_dir=Path(tmp) / "trace",
            fs_snapshot="0" * 64,
            duration_ms=12,
        )
        events = [
            json.loads(line)
            for line in trace_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    validator = Draft202012Validator(SCHEMA)
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, (event["seq"], errors[0].message if errors else "")

    assert events[0]["type"] == "session.started"
    assert events[-1]["type"] == "session.ended"
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert any(event["type"] == "context.assembled" for event in events)
    assert any(event["type"] == "fs.patch.applied" for event in events)