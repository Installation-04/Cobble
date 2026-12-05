import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import make_agent_cassettes as agents

MARKER = re.compile(r"\[cobble-task:[^\]\s]+\]")


def test_committed_cassettes_and_tree_are_up_to_date() -> None:
    assert agents.main(["--check"]) == 0


def test_every_task_has_its_cassettes() -> None:
    names = {p.name for p in agents.CASSETTES.glob(f"{agents.PREFIX}*.json")}
    for step in agents.load_steps():
        assert f"{agents.PREFIX}{step.ref}-worker-1.json" in names
        writer = f"{agents.PREFIX}{step.ref}-test-writer-1.json" in names
        assert writer is step.writer, step.ref  # demo tasks have no test-writer
    assert f"{agents.PREFIX}X-LOOP-worker-4.json" in names


def test_cassette_shape() -> None:
    for path in agents.CASSETTES.glob(f"{agents.PREFIX}*.json"):
        data = json.loads(path.read_text("utf-8"))
        assert data["version"] == 1
        marker = data["match"]["marker"]
        assert MARKER.fullmatch(marker)
        assert (
            path.name
            == f"{agents.PREFIX}{marker[len('[cobble-task:') : -1].replace(':', '-')}.json"
        )
        content = data["response"]["content"]
        assert content.strip()
        assert "```" in content or "````" in content or "<source>" in content


def test_shared_files_are_ordered_by_dependencies() -> None:
    agents.check_shared_files(agents.load_steps())


def test_unordered_tasks_sharing_a_file_are_rejected() -> None:
    a = agents.Step("T-1", "a", "M1", (), ("x.py",), "plan", True)
    b = agents.Step("T-2", "b", "M1", (), ("x.py",), "plan", True)
    try:
        agents.check_shared_files([a, b])
    except agents.SolutionError as exc:
        assert "x.py" in str(exc)
    else:
        raise AssertionError("expected a SolutionError")


def test_fence_grows_when_a_file_contains_one() -> None:
    assert agents.choose_fence(["plain\n"]) == ("```", "```")
    assert agents.choose_fence(["```\ncode\n```\n"]) == ("````", "````")


def test_whole_format_round_trip() -> None:
    files = {"a.md": "x\n", "b/c.py": "print(1)\n"}
    fence = agents.choose_fence([])
    reply = agents.render_reply("Ok.", files, fence)
    assert agents.parse_reply(reply, fence, list(files)) == files


def _review_cassette(ref: str, attempt: int) -> dict[str, object]:
    path = agents.CASSETTES / f"{agents.REVIEW_PREFIX}{ref}-reviewer-{attempt}.json"
    return json.loads(path.read_text("utf-8"))


def test_every_reviewed_task_has_its_review_cassette() -> None:
    names = {p.name for p in agents.CASSETTES.glob(f"{agents.REVIEW_PREFIX}*.json")}
    for step in agents.load_steps():
        has = f"{agents.REVIEW_PREFIX}{step.ref}-reviewer-1.json" in names
        assert has is (step.kind != "demo"), step.ref  # demo data is never reviewed


def test_review_cassettes_are_verdicts_matched_by_the_reviewer_marker() -> None:
    for path in agents.CASSETTES.glob(f"{agents.REVIEW_PREFIX}*.json"):
        data = json.loads(path.read_text("utf-8"))
        marker = data["match"]["marker"]
        assert MARKER.fullmatch(marker) and ":reviewer:" in marker, path.name
        assert (
            path.name
            == f"{agents.REVIEW_PREFIX}{marker[len('[cobble-task:') : -1]}.json".replace(
                ":reviewer:", "-reviewer-"
            )
        )
        verdict = json.loads(data["response"]["content"])
        assert verdict["verdict"] in ("approve", "request_changes")
        assert bool(verdict.get("issues")) is (verdict["verdict"] == "request_changes")


def test_one_task_is_sent_back_once_and_its_worker_does_what_was_asked() -> None:
    first = json.loads(_review_cassette(agents.REVIEW_REF, 1)["response"]["content"])  # type: ignore[index]
    second = json.loads(_review_cassette(agents.REVIEW_REF, 2)["response"]["content"])  # type: ignore[index]
    assert first == {"verdict": "request_changes", "issues": [agents.REVIEW_ISSUE]}
    assert second == {"verdict": "approve"}
    # every other task is approved at once
    others = [s.ref for s in agents.load_steps() if s.kind != "demo" and s.ref != agents.REVIEW_REF]
    for ref in others:
        content = _review_cassette(ref, 1)["response"]["content"]  # type: ignore[index]
        assert json.loads(content) == {"verdict": "approve"}, ref
    # the second worker answer adds the docstring the reviewer asked for, and nothing else
    path = agents.CASSETTES / f"{agents.PREFIX}{agents.REVIEW_REF}-worker-2.json"
    reply = json.loads(path.read_text("utf-8"))["response"]["content"]
    assert agents.REVIEW_TO.split("\n")[1] in reply
    # the reference solution itself is left as it was: the file of the task, and the final tree
    task_file = (agents.TASKS_DIR / agents.REVIEW_REF / agents.REVIEW_PATH).read_text("utf-8")
    assert agents.REVIEW_FROM in task_file
    assert "The todos and their last id" not in task_file
    assert "The todos and their last id" not in (agents.TREE_DIR / agents.REVIEW_PATH).read_text(
        "utf-8"
    )
