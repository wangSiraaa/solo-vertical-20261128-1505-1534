"""Two properly published rehearsal pages need distinguishable approval records."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from certplay.model import Corpus
from certplay.render import build_playback_page, page_artifact
from scripts import seed


def issue_page(corpus, out, approved_scope):
    art = build_playback_page(
        corpus, cert_id="cert-yamemuro", buyer="课堂甲",
        requested_languages=["ja"],
        name_choices={"ja": "山室"},
        public_name_range={"ja": approved_scope},
    )
    assert art.openable and [part.display_name for part in art.parts] == ["山室"]
    saved = page_artifact(corpus, art, str(out))
    return Path(saved["page"]), Path(saved["evidence"])


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        root = Path(temp)
        seed.build(str(root / "corpus"), "full")
        corpus = Corpus.from_directory(str(root / "corpus"))
        first, first_record = issue_page(corpus, root / "first.html", ["山室"])
        original = first.read_bytes()
        second, second_record = issue_page(corpus, root / "second.html", ["山室", "山室・別名"])
        assert first.read_bytes() == original == second.read_bytes()
        first_evidence = json.loads(first_record.read_text())
        second_evidence = json.loads(second_record.read_text())
        assert first_evidence["certificate"] == second_evidence["certificate"]
        print("正常对照：两次均选可公开的同一署名，两份旧页可原样打开，证书相同。")
        assert first_evidence != second_evidence, (
            "WEB2_1934_D02: 两个合规的公开名称范围共用完全相同的发页旁档，回看无法区分"
        )
