"""Phase 6: Explainable readiness score, weak answers, better phrasing, security summary,
roadmap, progress across attempts, and retry weak sections.

Privacy policy strictly enforced:
- Delivery coaching notes (pauses, fillers, WPM, restarts, looking away) are NEVER stored
  on the server or included in shared records — they stay client-side for the employee only.
- No emotion detection, no stutter scoring, no stored audio or video.
"""

from __future__ import annotations

from typing import Any

ALL_SECTIONS = ("Problem", "Demo", "Proof", "Limits", "Next step")


def _effective_verdict(q: dict[str, Any]) -> str:
    """Return final verdict for a question (follow-up verdict supersedes initial verdict if present)."""
    fu_v = (q.get("followup_verdict") or "").strip().lower()
    if fu_v in ("strong", "partial", "weak"):
        return fu_v
    ans_v = (q.get("answer_verdict") or "").strip().lower()
    if ans_v in ("strong", "partial", "weak"):
        return ans_v
    return "unanswered"


def compute_readiness_and_report(project: dict[str, Any]) -> dict[str, Any]:
    """Compute explainable readiness score (0-100), weak answers, security summary, roadmap, and attempt progress."""
    features: list[dict[str, Any]] = project.get("features") or []
    questions: list[dict[str, Any]] = project.get("questions") or []
    turns: list[dict[str, Any]] = project.get("pitch_history") or []
    attempts: list[dict[str, Any]] = project.get("attempts") or []
    active_attempt_id = project.get("active_attempt_id")
    secret_findings: list[dict[str, Any]] = project.get("secret_findings") or []
    commit_match = project.get("commit_match") or "untested"

    # Scope active attempt questions/turns when multiple attempts exist
    active_qs = [q for q in questions if not active_attempt_id or q.get("attempt_id") == active_attempt_id]
    active_turns = [t for t in turns if not active_attempt_id or t.get("attempt_id") == active_attempt_id]

    reasons: list[dict[str, Any]] = []

    # 1. Live App Evidence Coverage (up to 25 pts)
    testable = [f for f in features if f.get("prefix_resolved", True) and f.get("risk_level") == "safe"]
    working = [f for f in features if f.get("measured_status") == "working"]
    partial = [f for f in features if f.get("measured_status") == "partial"]
    not_found = [f for f in features if f.get("measured_status") == "not found"]

    if not testable:
        ev_pts = 15.0
        ev_reason = "No static safe GET routes detected; code-only evidence used."
    else:
        ratio_working = len(working) / max(1, len(testable))
        ev_pts = round(min(25.0, ratio_working * 25.0), 1)
        if partial or not_found:
            penalty = min(ev_pts, (len(partial) + len(not_found)) * 4.0)
            ev_pts = round(max(0.0, ev_pts - penalty), 1)
            broken_names = ", ".join(f["path"] for f in (partial + not_found)[:4])
            ev_reason = f"{len(working)}/{len(testable)} safe route(s) verified working; broken/missing: {broken_names}."
        elif working:
            ev_reason = f"{len(working)}/{len(testable)} safe route(s) verified working via live demo check."
        else:
            ev_pts = 5.0
            ev_reason = f"0/{len(testable)} safe routes checked live yet. Approve routes and run Demo Check."
    reasons.append({"category": "Live App Evidence", "points": ev_pts, "max_points": 25, "reason": ev_reason})

    # 2. Deployed Commit Integrity (up to 10 pts)
    if commit_match == "matched":
        cm_pts = 10.0
        cm_reason = "Deployed app commit matches the submitted repository HEAD."
    elif commit_match == "mismatch":
        cm_pts = 0.0
        cm_reason = "Deployed app commit differs from the submitted repository HEAD — redeploy before the visitor demo."
    else:
        cm_pts = 5.0
        cm_reason = "Deployed app did not expose a commit SHA header/meta tag (neutral score)."
    reasons.append({"category": "Deployment Integrity", "points": cm_pts, "max_points": 10, "reason": cm_reason})

    # 3. Security Hygiene (up to 15 pts)
    sec_deduction = min(15.0, len(secret_findings) * 5.0)
    sec_qs = [q for q in active_qs if q.get("shark") == "Security"]
    weak_sec_qs = [q for q in sec_qs if _effective_verdict(q) in ("weak", "unanswered")]
    sec_deduction = min(15.0, sec_deduction + len(weak_sec_qs) * 3.0)
    sec_pts = round(max(0.0, 15.0 - sec_deduction), 1)
    if not secret_findings and not weak_sec_qs:
        sec_reason = "No exposed secrets detected in scanned source files and no unresolved security doubts."
    else:
        parts = []
        if secret_findings:
            parts.append(f"{len(secret_findings)} potential secret(s) detected and redacted")
        if weak_sec_qs:
            parts.append(f"{len(weak_sec_qs)} weak/unanswered Security shark doubt(s)")
        sec_reason = "; ".join(parts) + "."
    reasons.append({"category": "Security Hygiene", "points": sec_pts, "max_points": 15, "reason": sec_reason})

    # 4. Pitch Section Coverage (up to 20 pts)
    practiced_sections = sorted({t["section"] for t in active_turns if t.get("section") in ALL_SECTIONS})
    cov_pts = round((len(practiced_sections) / len(ALL_SECTIONS)) * 20.0, 1)
    missing_sections = [s for s in ALL_SECTIONS if s not in practiced_sections]
    cov_reason = (
        f"Practiced {len(practiced_sections)}/{len(ALL_SECTIONS)} pitch sections."
        + (f" Still to practice: {', '.join(missing_sections)}." if missing_sections else " Full outline covered!")
    )
    reasons.append({"category": "Pitch Coverage", "points": cov_pts, "max_points": 20, "reason": cov_reason})

    # 5. Shark Q&A Defense Strength (up to 30 pts)
    if not active_qs:
        qa_pts = 15.0 if practiced_sections else 0.0
        qa_reason = (
            "No shark doubts raised yet for practiced sections."
            if practiced_sections
            else "No pitch submitted yet."
        )
    else:
        verdict_weights = {"strong": 1.0, "partial": 0.55, "weak": 0.2, "unanswered": 0.0}
        earned = sum(verdict_weights[_effective_verdict(q)] for q in active_qs)
        qa_pts = round((earned / len(active_qs)) * 30.0, 1)
        counts = {"strong": 0, "partial": 0, "weak": 0, "unanswered": 0}
        for q in active_qs:
            counts[_effective_verdict(q)] += 1
        qa_reason = (
            f"Answered {len(active_qs)} shark question(s): "
            f"{counts['strong']} strong, {counts['partial']} partial, "
            f"{counts['weak']} weak, {counts['unanswered']} unanswered."
        )
    reasons.append({"category": "Shark Q&A Defense", "points": qa_pts, "max_points": 30, "reason": qa_reason})

    total_score = round(min(100.0, sum(r["points"] for r in reasons)), 1)

    # Weak answers & better phrasing
    weak_answers: list[dict[str, Any]] = []
    weak_section_set: set[str] = set()
    for q in active_qs:
        eff = _effective_verdict(q)
        if eff in ("weak", "partial", "unanswered"):
            weak_section_set.add(q.get("section", "Demo"))
            weak_answers.append(
                {
                    "question_id": q["id"],
                    "section": q.get("section", ""),
                    "shark": q.get("shark", ""),
                    "claim": q.get("claim", ""),
                    "evidence": q.get("evidence", ""),
                    "question": q.get("question", ""),
                    "employee_answer": q.get("employee_answer", ""),
                    "verdict": eff,
                    "feedback": q.get("followup_feedback") or q.get("answer_feedback") or "Answer this doubt before the visitor demo.",
                    "better_answer": q.get("better_answer", ""),
                }
            )

    # Include unpracticed sections as retry candidates if no weak answers yet, or list both
    weak_sections = [s for s in ALL_SECTIONS if s in weak_section_set]
    if not weak_sections:
        weak_sections = list(missing_sections)

    # Security summary card (NEVER exposes secret values!)
    risky_routes = [
        {"name": f["name"], "evidence": f.get("evidence", ""), "warning": f.get("risk_warning", "")}
        for f in features
        if f.get("risk_level") == "side_effect" and f.get("method") in ("get", "route")
    ]
    unresolved_routes = [
        {"name": f["name"], "evidence": f.get("evidence", "")}
        for f in features
        if not f.get("prefix_resolved", True)
    ]
    security_summary = {
        "redacted_secrets_count": len(secret_findings),
        "redacted_secret_locations": [
            {"file": f.get("file", ""), "line": f.get("line", 0), "detector": f.get("detector", "secret")}
            for f in secret_findings[:20]
        ],
        "risky_get_routes": risky_routes,
        "unresolved_prefix_routes_count": len(unresolved_routes),
        "commit_match": commit_match,
        "security_shark_doubts": [
            {"question": q["question"], "evidence": q["evidence"], "verdict": _effective_verdict(q)}
            for q in sec_qs
        ],
    }

    # Actionable roadmap
    roadmap: list[str] = []
    if secret_findings:
        roadmap.append(
            f"Rotate and remove {len(secret_findings)} secret(s) detected in repository files (see Security Summary)."
        )
    if commit_match == "mismatch":
        roadmap.append("Redeploy the live app from the current repository HEAD so live behavior matches code.")
    if partial or not_found:
        paths = ", ".join(f["path"] for f in (partial + not_found)[:4])
        roadmap.append(f"Fix or transparently scope broken/missing routes before the demo: {paths}.")
    if risky_routes:
        rpaths = ", ".join(r["name"] for r in risky_routes[:3])
        roadmap.append(f"Convert state-changing GET routes to POST with CSRF protection: {rpaths}.")
    if weak_answers:
        secs = ", ".join(sorted({w["section"] for w in weak_answers}))
        roadmap.append(f"Retry weak sections ({secs}) using the evidence-backed phrasing suggestions.")
    if missing_sections:
        roadmap.append(f"Rehearse remaining pitch outline sections: {', '.join(missing_sections)}.")
    if not roadmap:
        roadmap.append("Run one final end-to-end timed rehearsal under your target visitor persona.")

    # Progress across attempts (chronological oldest -> newest with score deltas)
    ordered_attempts = list(reversed(attempts))
    attempt_progress: list[dict[str, Any]] = []
    prev_score: float | None = None
    for idx, att in enumerate(ordered_attempts, start=1):
        att_id = att["id"]
        att_qs = [q for q in questions if q.get("attempt_id") == att_id]
        score = att.get("readiness_score")
        if score is None and att_id == active_attempt_id:
            score = total_score
        delta = round(score - prev_score, 1) if (score is not None and prev_score is not None) else None
        if score is not None:
            prev_score = score
        attempt_progress.append(
            {
                "attempt_number": idx,
                "attempt_id": att_id,
                "visitor": att.get("visitor", "client"),
                "language": att.get("language", "en-IN"),
                "readiness_score": score,
                "delta": delta,
                "questions_count": len(att_qs),
                "strong_answers": sum(1 for q in att_qs if _effective_verdict(q) == "strong"),
                "created_at": att.get("created_at", ""),
                "is_active": att_id == active_attempt_id,
            }
        )

    return {
        "readiness_score": total_score,
        "readiness_reasons": reasons,
        "weak_answers": weak_answers,
        "weak_sections": weak_sections,
        "security_summary": security_summary,
        "roadmap": roadmap,
        "attempt_progress": attempt_progress,
        "privacy_guarantee": (
            "Delivery coaching notes (pauses, fillers, speaking pace, restarts, looking away) "
            "are computed locally in your browser and never stored on the server or shared."
        ),
    }


def render_report_markdown(project: dict[str, Any], report: dict[str, Any]) -> str:
    """Render a clean, shareable Markdown coaching report.

    Privacy guarantee: Server exports NEVER contain private browser delivery metrics,
    raw secret values, audio, or video.
    """
    lines: list[str] = [
        f"# AI Pitch Panel — Rehearsal Report",
        "",
        f"- **Project:** {project.get('description', 'Untitled project')}",
        f"- **Repository:** `{project.get('repo', '')}`",
        f"- **Live App:** `{project.get('base', '')}`",
        f"- **Repo Commit:** `{project.get('commit_sha') or 'unknown'}`",
        f"- **Deployed Commit Match:** `{project.get('commit_match') or 'untested'}`",
        f"- **Readiness Score:** **{report.get('readiness_score', 0)} / 100**",
        "",
        "> **Coaching Note:** This report is an evidence-backed rehearsal guide, not a lie detector or employee surveillance scorecard.",
        "",
        "## Score Breakdown",
        "",
        "| Category | Points | Reason |",
        "| --- | ---: | --- |",
    ]

    for r in report.get("readiness_reasons") or []:
        reason = str(r.get("reason", "")).replace("|", "\\|")
        lines.append(f"| {r.get('category', '')} | {r.get('points', 0)} / {r.get('max_points', 0)} | {reason} |")

    lines.extend(["", "## Fact Sheet Summary", ""])
    feats = project.get("features") or []
    if not feats:
        lines.append("- No static routes detected; code-only evidence used.")
    else:
        lines.append("| Route / Feature | Status | Measured | Evidence |")
        lines.append("| --- | --- | --- | --- |")
        for f in feats[:40]:
            name = str(f.get("name", "")).replace("|", "\\|")
            status = str(f.get("status", "untested"))
            measured = str(f.get("measured_status") or "untested")
            ev = str(f.get("evidence", "")).replace("|", "\\|")
            ptr = f.get("employee_file_pointer")
            if isinstance(ptr, dict) and ptr.get("file_path"):
                ev += f" · Employee file pointer: `{ptr['file_path']}`"
            lines.append(f"| `{name}` | {status} | {measured} | {ev} |")

    lines.extend(["", "## Weak or Incomplete Answers & Better Phrasing", ""])
    weak = report.get("weak_answers") or []
    if not weak:
        lines.append("- No weak or incomplete answers recorded in this attempt.")
    else:
        for w in weak:
            lines.extend(
                [
                    f"### {w.get('shark', 'Shark')} ({w.get('section', '')}) — `{str(w.get('verdict', '')).upper()}`",
                    f"- **Question:** {w.get('question', '')}",
                    f"- **Cited Evidence:** {w.get('evidence', '')}",
                    f"- **Feedback:** {w.get('feedback', '')}",
                    f"- **Stronger Phrasing:** {w.get('better_answer', '')}",
                    "",
                ]
            )

    sec = report.get("security_summary") or {}
    lines.extend(
        [
            "## Security Hygiene Summary",
            "",
            f"- **Redacted Secrets in Repo:** {sec.get('redacted_secrets_count', 0)} (values are never exported)",
            f"- **Risky Side-Effect GET Routes:** {len(sec.get('risky_get_routes') or [])}",
            f"- **Unresolved Router Prefixes:** {sec.get('unresolved_prefix_routes_count', 0)}",
            f"- **Deployed vs. Repo Commit:** `{sec.get('commit_match', 'untested')}`",
            f"- **Security Shark Doubts:** {len(sec.get('security_shark_doubts') or [])}",
            "",
            "## Actionable Roadmap",
            "",
        ]
    )
    for idx, step in enumerate(report.get("roadmap") or [], start=1):
        lines.append(f"{idx}. {step}")

    prog = report.get("attempt_progress") or []
    if prog:
        lines.extend(
            [
                "",
                "## Progress Across Attempts",
                "",
                "| Attempt | Visitor | Language | Score | Change | Strong Answers |",
                "| --- | --- | --- | ---: | ---: | ---: |",
            ]
        )
        for a in prog:
            score_str = f"{a['readiness_score']}/100" if a.get("readiness_score") is not None else "—"
            delta = a.get("delta")
            delta_str = "—" if delta is None else (f"+{delta}" if delta >= 0 else str(delta))
            active_tag = " (current)" if a.get("is_active") else ""
            lines.append(
                f"| #{a.get('attempt_number')}{active_tag} | {a.get('visitor')} | {a.get('language')} | "
                f"{score_str} | {delta_str} | {a.get('strong_answers', 0)}/{a.get('questions_count', 0)} |"
            )

    lines.extend(
        [
            "",
            "---",
            f"*{report.get('privacy_guarantee', 'Private browser delivery metrics are excluded from server exports.')}*",
            "",
        ]
    )
    return "\n".join(lines)
