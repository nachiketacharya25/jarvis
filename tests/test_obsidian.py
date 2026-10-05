import os
import time

from conftest import run

from nach.obsidian import frontmatter


def setup(nach):
    core, parts, _ = nach()
    return parts["memory"], parts["vault"]


def test_projection_layout_and_privacy(nach):
    m, v = setup(nach)
    run(m.remember("The user prefers dark mode", "preference"))
    run(m.remember("Meridian uses Account Aggregator for bank data", "project", key="project:meridian"))
    run(m.remember("The user shipped Meridian v2", "episodic", key="project:meridian"))
    run(m.remember("The user has a doctor appointment about anxiety", "semantic", privacy="sensitive"))
    run(v.sync())
    root = v.root
    assert (root / "README.md").exists()
    profile = (root / "Profile.md").read_text()
    assert "## Preferences" in profile and "The user prefers dark mode ^m-" in profile
    assert "anxiety" not in profile                                   # sensitive never leaves the DB
    proj = (root / "Projects/Meridian.md").read_text()
    assert frontmatter(proj)["type"] == "project" and "Account Aggregator" in proj
    day = time.strftime("%Y-%m-%d")
    journal = (root / f"Journal/{day}.md").read_text()
    assert "shipped Meridian v2 — [[Projects/Meridian|Meridian]] ^m-" in journal


def test_human_edits_win(nach):
    m, v = setup(nach)
    a, _ = run(m.remember("The user prefers dark mode", "preference"))
    b, _ = run(m.remember("The user drinks coffee at 4pm", "preference"))
    run(v.sync())
    p = v.root / "Profile.md"
    text = p.read_text()
    text = text.replace("The user prefers dark mode", "The user prefers light mode")        # edit
    text = "\n".join(l for l in text.splitlines() if "coffee" not in l) + "\n"           # delete
    text = text.replace("<!-- nach:end preferences -->", "- The user hates meetings before 10am\n<!-- nach:end preferences -->")
    text = text.replace("# Profile", "# Profile\n\nMy own notes stay put.")              # outside block
    p.write_text(text)
    stats = run(v.sync())
    assert stats["human_edits"] == 3
    ia = m.get(a)
    assert ia.content == "The user prefers light mode" and ia.confidence == 1.0
    assert "obsidian:Profile.md" in ia.meta["sources"]
    assert m.get(b).archived
    added = [i for i in m.list("preference") if "meetings" in i.content]
    assert added and added[0].source == "obsidian:Profile.md"
    after = p.read_text()
    assert "My own notes stay put." in after and "light mode" in after and "coffee" not in after
    assert f"^m-{added[0].id}" in after                               # human line now linked to its memory


def test_flush_notices_human_edit_by_mtime(nach):
    m, v = setup(nach)
    a, _ = run(m.remember("The user's goal is to run a marathon", "goal"))
    run(v.flush())
    p = v.root / "Profile.md"
    p.write_text(p.read_text().replace("run a marathon", "run a half marathon"))
    os.utime(p, (time.time() + 5, time.time() + 5))
    run(v.flush())
    assert m.get(a).content == "The user's goal is to run a half marathon"


def test_ingest_knowledge_notes(nach):
    m, v = setup(nach)
    v.init()
    note = v.root / "Knowledge/stack.md"
    note.write_text("---\ntitle: stack\n---\n# Stack\n## Backend\nFastAPI on Fly.io\n## Frontend\nSvelteKit\n")
    (v.root / "Knowledge/private.md").write_text("---\nnach: ignore\n---\nnothing to see\n")
    assert run(v.sync())["notes_ingested"] == 2
    hits = run(m.recall("what backend framework do I use fastapi"))
    assert hits[0].source == "obsidian:Knowledge/stack.md" and hits[0].confidence == 1.0
    assert not any("nothing to see" in i.content for i in m.list())
    # edit one section, drop another
    note.write_text("# Stack\n## Backend\nLitestar on Fly.io\n")
    os.utime(note, (time.time() + 5, time.time() + 5))
    s = run(v.sync())
    live = [i.content for i in m.list("semantic")]
    assert any("Litestar" in c for c in live) and not any("FastAPI" in c or "SvelteKit" in c for c in live)
    assert s["notes_removed"] >= 1
    note.unlink()
    run(v.sync())
    assert not [i for i in m.list("semantic") if i.source.startswith("obsidian:Knowledge/stack")]


def test_repeated_sync_is_stable(nach):
    m, v = setup(nach)
    run(m.remember("The user prefers dark mode", "preference"))
    run(v.sync())
    before = (v.root / "Profile.md").read_text()
    assert run(v.sync())["blocks_written"] == 0
    assert (v.root / "Profile.md").read_text() == before
