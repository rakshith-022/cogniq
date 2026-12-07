"""Question bank: browsing, filtering, and CSV bulk import."""
import io
import csv


def test_bank_browse_returns_seeded_or_empty(client, teacher_headers):
    # this test's database is fresh (no seed.py run against it), so the bank
    # is legitimately empty here - the point is the endpoint works, not that
    # it has content, which is exercised separately in the import test below.
    r = client.get("/bank", headers=teacher_headers)
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_bank_topics_endpoint(client, teacher_headers):
    r = client.get("/bank/topics", headers=teacher_headers)
    assert r.status_code == 200
    assert "topics" in r.json()


def test_contribute_and_retrieve_mcq_item(client, teacher_headers):
    r = client.post("/bank", headers=teacher_headers, json={
        "topic": "Testing", "type": "mcq", "prompt": "1+1?", "suggested_marks": 1,
        "options": ["1", "2"], "correct_option_index": 1,
    })
    assert r.status_code == 200
    item = r.json()
    assert item["options"] == ["1", "2"]          # regression guard for the
    assert item["correct_option_index"] == 1       # JSON-field serialization bug


def test_contribute_subjective_item_reference_answers_roundtrip(client, teacher_headers):
    r = client.post("/bank", headers=teacher_headers, json={
        "topic": "Testing", "type": "subjective", "prompt": "Explain Y.",
        "reference_answers": ["First phrasing.", "Second phrasing."],
    })
    item = r.json()
    assert item["reference_answers"] == ["First phrasing.", "Second phrasing."]


def test_contribute_coding_item_test_cases_roundtrip(client, teacher_headers):
    r = client.post("/bank", headers=teacher_headers, json={
        "topic": "Testing", "type": "coding", "prompt": "Double it.",
        "language": "python", "test_cases": [{"input": "2", "expected_output": "4"}],
    })
    item = r.json()
    assert item["test_cases"] == [{"input": "2", "expected_output": "4"}]


def test_bank_filter_by_topic(client, teacher_headers):
    client.post("/bank", headers=teacher_headers,
                json={"topic": "TopicA", "type": "mcq", "prompt": "q1", "options": ["a", "b"], "correct_option_index": 0})
    client.post("/bank", headers=teacher_headers,
                json={"topic": "TopicB", "type": "mcq", "prompt": "q2", "options": ["a", "b"], "correct_option_index": 0})
    r = client.get("/bank", headers=teacher_headers, params={"topic": "TopicA"})
    items = r.json()
    assert len(items) == 1
    assert items[0]["topic"] == "TopicA"


def test_csv_import_valid_and_invalid_rows(client, teacher_headers):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["topic", "difficulty", "type", "prompt", "marks", "options",
                      "correct_option_index", "reference_answers", "starter_code", "language", "test_cases"])
    writer.writerow(["Imported", "easy", "mcq", "Valid MCQ?", "2", "Yes|No", "0", "", "", "", ""])
    writer.writerow(["Imported", "easy", "mcq", "Invalid MCQ - no options", "2", "", "", "", "", "", ""])
    csv_content = buf.getvalue()

    files = {"file": ("test.csv", csv_content, "text/csv")}
    r = client.post("/bank/import", headers=teacher_headers, files=files)
    assert r.status_code == 200
    result = r.json()
    assert result["added"] == 1
    assert len(result["errors"]) == 1


def test_csv_import_rejects_non_csv_file(client, teacher_headers):
    files = {"file": ("test.txt", "not a csv", "text/plain")}
    r = client.post("/bank/import", headers=teacher_headers, files=files)
    assert r.status_code == 400


def test_import_template_downloadable(client, teacher_headers):
    r = client.get("/bank/import/template", headers=teacher_headers)
    assert r.status_code == 200
    assert "topic,difficulty,type" in r.text
