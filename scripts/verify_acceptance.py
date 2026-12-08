"""One-shot verification of the brief's acceptance checklist.

Covers, against freshly-built corpora:

1. 普通件（真迁移、字节/摘要一致、有日文名称许可）-> 可交。
2. 迁移指向乙展期字节（页面同名）-> 原售页留待（拒绝出页）。
3. 恢复真迁移 + 馆员许可改为公开化名 -> 仍从甲展期出页，显示该允许化名，
   脚注内容核可发布。
4. 缺档语言只暂缓该语言，不因另版字幕换期次创作者。
5. 可携带证据可在断档时离线重验。
6. 领页请求即查档范围：新语言到货可取；搬柜未开只返回到货常用语。
7. 复验新语言到货 + 旧库关闭 + 公开范围收窄：发出页与未发部分均有依据。

Run:  python3 -m scripts.verify_acceptance
"""
from __future__ import annotations

import json
import os
import tempfile

import scripts.seed as seed
from certplay.folio import (
    directory_entry, fetch_material, portable_evidence,
    verify_directory_entry, verify_portable,
)
from certplay.model import Corpus, MigrationRow, build_migration
from certplay.reconstruct import attribution_material
from certplay.render import build_playback_page


def _corpus(variant: str) -> Corpus:
    root = tempfile.mkdtemp(prefix=f"accept-{variant}-")
    seed.build(root, variant)
    return Corpus.from_directory(root)


def check(name: str, cond: bool, detail: str = "") -> dict:
    return {"check": name, "ok": bool(cond), "detail": detail}


def main() -> dict:
    results = []

    # 1) True migration + ja name granted -> servable.
    c = _corpus("true")
    r = attribution_material(c, "cert-yamemuro")
    ja = r.languages[0]
    art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家")
    results.append(check(
        "1 真迁移可交", ja.released and art.openable and ja.display_name == "山室",
        f"released={ja.released} name={ja.display_name} same_promise={ja.same_promise}"))

    # 2) Migration aliased to 乙展期 bytes -> original page withheld.
    c = _corpus("alias")
    art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家")
    results.append(check(
        "2 别名迁移留待", not art.openable
        and art.withheld[0]["code"] == "migration_mismatch",
        json.dumps(art.withheld, ensure_ascii=False)))

    # 3) Restore true migration + license narrowed to sanctioned pseudonym.
    c = _corpus("alias")
    cert = c.certificates["cert-yamemuro"]
    truth = c.manifests[str(cert.manifest_digest)].entry("ja").fragment_digest
    true_mig = build_migration("甲展期", "旧柜", "新柜",
                               [MigrationRow("ja", "旧柜", "新柜", truth)],
                               c.issuer_keys["migration-key"])
    c.migrations[str(true_mig.address)] = true_mig
    c.place_in_cabinet("新柜", "ja", str(truth))
    art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                              public_name_range={"ja": ["山室・別名"]})
    ja_part = art.parts[0] if art.parts else None
    results.append(check(
        "3 恢复真迁移+化名出页",
        art.openable and ja_part.display_name == "山室・別名"
        and art.evidence["issuance"] == "甲展期"
        and len(ja_part.fields.get("footnote_lines", [])) == 2,
        f"name={ja_part.display_name if ja_part else None} issuance={art.issuance}"))

    # 4) Missing language only delays that language.
    c = _corpus("missing")
    art = build_playback_page(c, cert_id="cert-yamemuro", buyer="买家",
                              language_choice="ja")
    results.append(check(
        "4 缺档仅暂缓一语言",
        art.openable and [p.language for p in art.parts] == ["ja"]
        and any(w["language"] == "zh" for w in art.withheld),
        f"parts={[p.language for p in art.parts]} withheld={[w['language'] for w in art.withheld]}"))

    # 5) Portable evidence re-verifies offline.
    c = _corpus("full")
    bundle = portable_evidence(c, cert_id="cert-yamemuro", languages=["ja"])
    res = verify_portable(bundle, evidence_key=c.evidence_key)
    entry = directory_entry(c, cert_id="cert-yamemuro", languages=["ja"])
    res2 = verify_directory_entry(entry, evidence_key=c.evidence_key,
                                  issuer_keys=c.issuer_keys)
    results.append(check("5 断档离线重验", res["ok"] and res2["ok"],
                         json.dumps({"portable": res["problems"],
                                     "entry": res2["problems"]}, ensure_ascii=False)))

    # 6) Minimal fetch: new language + cabinet move.
    c = _corpus("full")
    got = fetch_material(c, cert_id="cert-yamemuro", languages=["ja", "zh"],
                         available_cabinets=["新柜"])
    moved = fetch_material(c, cert_id="cert-yamemuro", languages=["ja"],
                           available_cabinets=["旧柜"])
    results.append(check(
        "6 领页请求即查档范围",
        got["scope"]["served"] == ["ja", "zh"] and moved["scope"]["pending"] == ["ja"],
        json.dumps({"served": got["scope"]["served"], "pending": moved["scope"]["pending"]},
                   ensure_ascii=False)))

    # 7) Re-verify: new language in, old cabinet closed, scope narrowed.
    c = _corpus("full")
    art = build_playback_page(c, cert_id="cert-yamemuro", buyer="复验",
                              public_name_range={"ja": ["山室・別名"],
                                                 "zh": ["博物馆之友"]})
    r = attribution_material(c, "cert-yamemuro")
    withheld = art.withheld
    zh_basis = [l for l in r.languages if l.language == "zh"][0]
    released_ok = bool(art.parts) and art.parts[0].basis["issuance"] == "甲展期"
    withheld_ok = bool(withheld) and withheld[0]["detail"]["language"] == "zh" \
        and zh_basis.promised_digest is not None
    results.append(check(
        "7 发出/未发均有依据", released_ok and withheld_ok,
        json.dumps({"released": [p.language for p in art.parts],
                    "withheld": [w["language"] for w in withheld],
                    "zh_promised": zh_basis.promised_digest}, ensure_ascii=False)))

    ok = all(x["ok"] for x in results)
    return {"all_ok": ok, "checks": results}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
