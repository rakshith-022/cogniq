"""
COGNIQ - Question Bank router

Browsing, filtering, and contributing to the shared library of pre-authored
questions. This is the "predefined datasets with answers" a teacher uses to
schedule an exam quickly instead of hand-typing every prompt, distractor, and
reference answer from scratch each time.

Items are visible to every teacher (is_public=True, which is what the seed
data uses). A teacher can also contribute their own items back to the bank
for reuse across their own future exams.
"""
import json
import csv
import io
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.orm import Session
from typing import List, Optional

from database import get_db
import audit
import models, schemas, auth

router = APIRouter(prefix="/bank", tags=["question-bank"])


def _out(item: models.QuestionBankItem) -> dict:
    return {
        "id": item.id,
        "topic": item.topic,
        "difficulty": item.difficulty,
        "type": item.type.value,
        "prompt": item.prompt,
        "suggested_marks": item.suggested_marks,
        "options": json.loads(item.options_json or "[]"),
        "correct_option_index": item.correct_option_index,
        "reference_answers": json.loads(item.reference_answers_json or "[]"),
        "starter_code": item.starter_code or "",
        "language": item.language or "python",
        "test_cases": json.loads(item.test_cases_json or "[]"),
        "is_public": item.is_public,
    }


@router.get("/topics")
def list_topics(db: Session = Depends(get_db), teacher: models.User = Depends(auth.require_teacher)):
    """Distinct topics currently in the bank, with a count per topic - powers the filter dropdown."""
    rows = db.query(models.QuestionBankItem.topic).filter(
        models.QuestionBankItem.is_public == True  # noqa: E712
    ).all()
    counts = {}
    for (topic,) in rows:
        counts[topic] = counts.get(topic, 0) + 1
    return {"topics": [{"topic": t, "count": c} for t, c in sorted(counts.items())]}


@router.get("", response_model=List[schemas.BankItemOut])
def browse(
    topic: Optional[str] = None,
    type: Optional[str] = None,
    difficulty: Optional[str] = None,
    search: Optional[str] = Query(None, description="Matches against the question prompt"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    teacher: models.User = Depends(auth.require_teacher),
):
    q = db.query(models.QuestionBankItem).filter(models.QuestionBankItem.is_public == True)  # noqa: E712
    if topic:
        q = q.filter(models.QuestionBankItem.topic == topic)
    if type:
        q = q.filter(models.QuestionBankItem.type == type)
    if difficulty:
        q = q.filter(models.QuestionBankItem.difficulty == difficulty)
    if search:
        q = q.filter(models.QuestionBankItem.prompt.ilike(f"%{search}%"))
    items = (q.order_by(models.QuestionBankItem.topic, models.QuestionBankItem.id)
              .offset(offset).limit(limit).all())
    # Built manually via _out() rather than handed to Pydantic as raw ORM
    # objects: the model stores options/reference_answers/test_cases as JSON
    # TEXT columns (options_json etc.), and Pydantic's from_attributes mode
    # looks for an attribute matching the schema field name exactly - it has
    # no idea "test_cases" should come from parsing "test_cases_json" - so it
    # silently fell back to the field's default ([]) instead of erroring,
    # which is a nastier failure mode than a crash would have been.
    return [_out(i) for i in items]


@router.get("/{item_id}", response_model=schemas.BankItemOut)
def get_item(item_id: int, db: Session = Depends(get_db),
             teacher: models.User = Depends(auth.require_teacher)):
    item = db.query(models.QuestionBankItem).filter(models.QuestionBankItem.id == item_id).first()
    if not item:
        raise HTTPException(404, "Bank item not found")
    return _out(item)


@router.post("", response_model=schemas.BankItemOut)
def contribute(payload: schemas.BankItemIn, db: Session = Depends(get_db),
               teacher: models.User = Depends(auth.require_teacher)):
    """A teacher adds their own question to the shared bank for reuse later."""
    if payload.type not in ("mcq", "subjective", "coding"):
        raise HTTPException(400, "type must be mcq, subjective, or coding")

    item = models.QuestionBankItem(
        topic=payload.topic,
        difficulty=payload.difficulty,
        type=payload.type,
        prompt=payload.prompt,
        suggested_marks=payload.suggested_marks,
        options_json=json.dumps(payload.options or []),
        correct_option_index=payload.correct_option_index,
        reference_answers_json=json.dumps(payload.reference_answers or []),
        starter_code=payload.starter_code or "",
        language=payload.language or "python",
        test_cases_json=json.dumps(payload.test_cases or []),
        created_by=teacher.id,
        is_public=payload.is_public,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _out(item)


# ---------------------------------------------------------------------------
# Bulk import
# ---------------------------------------------------------------------------
CSV_COLUMNS = [
    "topic", "difficulty", "type", "prompt", "marks",
    "options", "correct_option_index", "reference_answers",
    "starter_code", "language", "test_cases",
]


@router.get("/import/template")
def download_template():
    """
    A ready-to-fill CSV with the exact headers the importer expects, plus one
    worked example row per question type. Handed out instead of just
    documenting the format in prose, because a teacher pasting real content
    into a spreadsheet needs to see exactly where each field goes.
    """
    import io, csv as csv_mod
    buf = io.StringIO()
    writer = csv_mod.writer(buf)
    writer.writerow(CSV_COLUMNS)
    writer.writerow([
        "Data Structures & Algorithms", "easy", "mcq",
        "Which data structure uses LIFO order?", "2",
        "Stack|Queue|Array|Graph", "0", "", "", "", "",
    ])
    writer.writerow([
        "Operating Systems", "medium", "subjective",
        "Explain the difference between a process and a thread.", "5",
        "", "", "A process is independent with its own memory; a thread shares memory within a process.|Processes are isolated, threads share resources within one process.",
        "", "", "",
    ])
    writer.writerow([
        "Python Programming", "easy", "coding",
        "Read an integer and print its square.", "4",
        "", "", "",
        "n = int(input())\n# your code here", "python",
        '[{"input": "5", "expected_output": "25"}, {"input": "0", "expected_output": "0"}]',
    ])
    from fastapi import Response
    return Response(
        content=buf.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="cogniq_bank_import_template.csv"'},
    )


@router.post("/import")
async def bulk_import(file: UploadFile = File(...), db: Session = Depends(get_db),
                       teacher: models.User = Depends(auth.require_teacher)):
    """
    Bulk-add bank items from a CSV (the format `download_template()` hands
    out). Every row is validated independently - one bad row doesn't fail the
    whole file, it's just reported back with its row number and reason, so a
    teacher importing 40 questions from a spreadsheet doesn't lose the other
    39 because row 17 had a typo.

    Multi-value fields use `|` as a separator (options, reference_answers)
    since commas already have meaning inside CSV and inside the question text
    itself. test_cases is a JSON string, since test cases are structured data
    that doesn't fit a flat delimited format.
    """
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only .csv files are supported. Download the template for the exact format.")

    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")  # handles Excel's BOM-prefixed CSV export
    except UnicodeDecodeError:
        raise HTTPException(400, "Could not read file as UTF-8 text. Re-save as CSV UTF-8 from Excel/Sheets.")

    reader = csv.DictReader(io.StringIO(text))
    missing_cols = [c for c in ("topic", "type", "prompt") if c not in (reader.fieldnames or [])]
    if missing_cols:
        raise HTTPException(400, f"Missing required column(s): {', '.join(missing_cols)}. "
                                  f"Download the template to see the exact expected headers.")

    added, errors = [], []
    for row_num, row in enumerate(reader, start=2):  # row 1 is the header
        try:
            topic = (row.get("topic") or "").strip()
            qtype = (row.get("type") or "").strip().lower()
            prompt = (row.get("prompt") or "").strip()
            if not topic or not prompt:
                errors.append({"row": row_num, "error": "topic and prompt are required"})
                continue
            if qtype not in ("mcq", "subjective", "coding"):
                errors.append({"row": row_num, "error": f"type must be mcq/subjective/coding, got '{qtype}'"})
                continue

            marks = float(row.get("marks") or 5)
            difficulty = (row.get("difficulty") or "medium").strip().lower()
            if difficulty not in ("easy", "medium", "hard"):
                difficulty = "medium"

            options = [o.strip() for o in (row.get("options") or "").split("|") if o.strip()]
            correct_idx = row.get("correct_option_index")
            correct_idx = int(correct_idx) if correct_idx not in (None, "") else None
            if qtype == "mcq" and (not options or correct_idx is None):
                errors.append({"row": row_num, "error": "mcq rows need options and correct_option_index"})
                continue

            ref_answers = [r.strip() for r in (row.get("reference_answers") or "").split("|") if r.strip()]
            if qtype == "subjective" and not ref_answers:
                errors.append({"row": row_num, "error": "subjective rows need at least one reference_answers entry"})
                continue

            test_cases = []
            if qtype == "coding":
                raw_tc = (row.get("test_cases") or "").strip()
                if not raw_tc:
                    errors.append({"row": row_num, "error": "coding rows need a test_cases JSON list"})
                    continue
                try:
                    test_cases = json.loads(raw_tc)
                    if not isinstance(test_cases, list):
                        raise ValueError
                except (json.JSONDecodeError, ValueError):
                    errors.append({"row": row_num, "error": "test_cases is not valid JSON list - check the template"})
                    continue

            item = models.QuestionBankItem(
                topic=topic, difficulty=difficulty, type=qtype, prompt=prompt,
                suggested_marks=marks,
                options_json=json.dumps(options),
                correct_option_index=correct_idx,
                reference_answers_json=json.dumps(ref_answers),
                starter_code=(row.get("starter_code") or ""),
                language=(row.get("language") or "python").strip() or "python",
                test_cases_json=json.dumps(test_cases),
                created_by=teacher.id,
                is_public=True,
            )
            db.add(item)
            added.append(row_num)
        except Exception as e:
            errors.append({"row": row_num, "error": str(e)})

    db.commit()
    audit.record(db, teacher, "bank.imported", "bank", "", {"added": len(added), "errors": len(errors)})
    return {"added": len(added), "errors": errors, "total_rows_processed": len(added) + len(errors)}
