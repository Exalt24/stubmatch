import json

from stubmatch.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def audit_args(data, statement="statement.txt", schedule="schedule.txt"):
    return ["audit", "--schedule", str(data / schedule), "--statement", str(data / statement), "--rates", str(data / "rates.json")]


def test_audit_of_the_faulty_statement_exits_1_and_prints_the_net(capsys, data):
    code, out, _ = run(capsys, *audit_args(data))
    assert code == 1
    assert "-653.33" in out and "WRONG_RATE" in out and "MISSING_TRIP" in out


def test_audit_of_the_clean_statement_exits_0(capsys, data):
    code, out, _ = run(capsys, *audit_args(data, statement="statement_clean.txt"))
    assert code == 0 and "Every line matches." in out


def test_audit_works_straight_from_the_pdfs(capsys, data):
    code, out, _ = run(capsys, *audit_args(data, "statement.pdf", "schedule.pdf"))
    assert code == 1 and "-653.33" in out


def test_json_output_carries_amounts_as_strings(capsys, data):
    code, out, _ = run(capsys, *audit_args(data), "--format", "json")
    doc = json.loads(out)
    assert code == 1 and doc["net"] == "-653.33" and len(doc["discrepancies"]) == 8
    assert {d["kind"] for d in doc["discrepancies"]} >= {"WRONG_RATE", "DUPLICATE_LINE"}


def test_a_rate_override_changes_what_is_expected(capsys, data):
    code, out, _ = run(capsys, *audit_args(data, statement="statement_clean.txt"), "--rate", "CA:X50=215.00")
    assert code == 1 and "WRONG_RATE" in out and "expected 215.00" in out


def test_a_bad_override_and_a_missing_file_exit_2(capsys, data, tmp_path):
    code, _, err = run(capsys, *audit_args(data), "--rate", "nonsense")
    assert code == 2 and "--rate must look like" in err
    code, _, err = run(capsys, "audit", "--schedule", str(tmp_path / "nope.txt"), "--statement", str(data / "statement.txt"), "--rates", str(data / "rates.json"))
    assert code == 2 and "stubmatch:" in err


def test_a_statement_whose_total_is_wrong_exits_2(capsys, data, tmp_path):
    bad = tmp_path / "bad.txt"
    bad.write_text((data / "statement_clean.txt").read_text(encoding="utf-8").replace("TOTAL GROSS 9976.79", "TOTAL GROSS 9976.80"), encoding="utf-8")
    code, out, _ = run(capsys, "audit", "--schedule", str(data / "schedule.txt"), "--statement", str(bad), "--rates", str(data / "rates.json"))
    assert code == 2 and "STATEMENT_TOTAL_MISMATCH" in out


def test_schedule_command_lists_trips(capsys, data):
    code, out, _ = run(capsys, "schedule", str(data / "schedule.pdf"))
    assert code == 0 and "TR1002" in out and "ZZA ZZC ZZD ZZA" in out
    code, out, _ = run(capsys, "schedule", str(data / "schedule.txt"), "--format", "json")
    assert json.loads(out)["trips"][1]["tafb"] == "29:30"


def test_brief_output_has_one_line_per_flag(capsys, data):
    code, out, _ = run(capsys, *audit_args(data), "--brief")
    flag_lines = [l for l in out.splitlines() if l.startswith("TR1")]
    assert code == 1 and len(flag_lines) == 8
    assert "trip" in out and "WRONG_RATE" in out and "is not on the schedule" not in out
