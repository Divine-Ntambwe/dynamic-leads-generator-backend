import os
import json
import ast
import asyncio
from datetime import date, timedelta, datetime
from mailer import send_email

FRONTEND_URL = os.getenv(
    "FRONTEND_URL",
    "https://dynamic-leads-generator-frontend-iota.vercel.app"
)


# ── Helpers ────────────────────────────────────────────────────────────────

def _parse_job_details(raw):
    """Normalise the jobs.job_details JSON column into a flat dict of search params."""
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return {}
    if not isinstance(raw, dict):
        return {}
    if "extra_details" in raw and isinstance(raw["extra_details"], dict):
        return raw["extra_details"]
    return raw


def _flatten_email(value) -> str:
    """Normalise lead emails (handles list, stringified list, plain string, None)."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v).strip() for v in value if v)

    s = str(value).strip()
    if not s or s.lower() in ("none", "null"):
        return ""

    if s.startswith("[") and s.endswith("]"):
        try:
            parsed = json.loads(s)
        except Exception:
            try:
                parsed = ast.literal_eval(s)
            except Exception:
                parsed = None
        if isinstance(parsed, (list, tuple)):
            return ", ".join(str(v).strip() for v in parsed if v)

    return s


def _clean_text(value, default: str = "—") -> str:
    if value is None:
        return default
    s = str(value).strip()
    if not s or s.lower() in ("none", "null"):
        return default
    return s


# ── Main entry point ───────────────────────────────────────────────────────

async def run_digest_for_user(row: dict, pool):
    user_email = row["user_email"]
    recipient  = row["recipient_email"] or user_email
    job_id     = None

    # Explicit toggle flags (TC_10–TC_13)
    include_new_leads        = bool(row.get("new_leads", True))
    include_contacted_leads  = bool(row.get("contacted_leads", False))

    print(f"[Digest] Toggles for {user_email} → "
          f"new_leads={include_new_leads}, contacted_leads={include_contacted_leads}")

    if not row.get("job_id"):
        print(f"[Digest] Skipping {user_email}: no job_id linked to digest settings.")
        return

    # ── Fetch source job ───────────────────────────────────────────────
    try:
        async with pool.acquire() as conn:
            source_job = await conn.fetchrow(
                """
                SELECT name, lead_type, target_leads, job_details
                FROM jobs
                WHERE id = $1 AND user_email = $2
                """,
                row["job_id"],
                user_email,
            )
            if not source_job:
                print(f"[Digest] WARNING: job_id {row['job_id']} not found for {user_email}")
                return
    except Exception as e:
        print(f"[Digest] ERROR fetching source job: {e}")
        return

    extra     = _parse_job_details(source_job["job_details"])
    lead_type = source_job["lead_type"] or row.get("lead_type")
    if not lead_type:
        print(f"[Digest] Skipping {user_email}: lead_type missing.")
        return

    target_num = source_job["target_leads"] or row.get("target_leads") or 10

    job_params = {
        "email":           user_email,
        "job_name":        f"[Weekly Digest] {source_job['name'] or 'Auto-run'}",
        "lead_type":       lead_type,
        "target_num":      target_num,
        "location":        extra.get("location", ""),
        "industry":        extra.get("industry", ""),
        "job_title":       extra.get("job_title", ""),
        "job_position":    extra.get("job_position", ""),
        "employee_range":  extra.get("employee_range", 0),
        "custom_keywords": extra.get("custom_keywords", ""),
        "custom_type":     extra.get("custom_type", ""),
        "extra_details":   extra,
    }

    print(f"[Digest] Running scrape for {user_email}")

    try:
        async with pool.acquire() as conn:
            job_id = await conn.fetchval(
                """
                INSERT INTO jobs (
                    user_email, name, lead_type, status,
                    target_leads, triggered_at, updated_at, job_details
                ) VALUES ($1, $2, $3, 'running', $4, NOW(), NOW(), $5)
                RETURNING id
                """,
                user_email,
                job_params["job_name"],
                job_params["lead_type"],
                job_params["target_num"],
                json.dumps(extra),
            )
            print(f"[Digest] Created job {job_id}")

            industry_filter = extra.get("industry") or ""
            if industry_filter:
                await conn.execute(
                    "DELETE FROM visited_urls WHERE query LIKE $1",
                    f"%{industry_filter}%",
                )

        # ── Run orchestrator ───────────────────────────────────────────
        from orchestrator import ScraperOrchestrator
        orchestrator = ScraperOrchestrator(job_params, job_id)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None, lambda: asyncio.run(orchestrator.run())
        )

        # ── Read results ───────────────────────────────────────────────
        async with pool.acquire() as conn:
            leads_found = await conn.fetchval(
                "SELECT COUNT(*) FROM leads WHERE job_id = $1", job_id
            ) or 0

            await conn.execute(
                """
                UPDATE jobs
                SET status = 'complete', leads = $1, updated_at = NOW()
                WHERE id = $2
                """,
                leads_found, job_id,
            )
            print(f"[Digest] Job {job_id} complete — {leads_found} leads found")

            # TC_9 / TC_10: only fetch lead details when new_leads is ON
            lead_details = []
            if include_new_leads and leads_found > 0:
                lead_details = await _fetch_lead_details(conn, job_id)

            # TC_11 / TC_12: only fetch contacted count when toggle is ON
            contacted_count = None
            if include_contacted_leads:
                contacted_count = await _fetch_contacted_count(conn, job_id)

        # ── Decide which TC scenario applies (for logging clarity) ─────
        if include_new_leads and include_contacted_leads:
            print(f"[Digest] TC_9 / TC_11 path — both sections included")
        elif include_new_leads and not include_contacted_leads:
            print(f"[Digest] TC_12 path — new leads only, no contacted section")
        elif not include_new_leads and include_contacted_leads:
            print(f"[Digest] TC_10 path — contacted only, no new leads section")
        else:
            print(f"[Digest] TC_13 path — both toggles OFF, no content sections")

        _send_summary_email(
            to=recipient,
            job_id=job_id,
            job_name=job_params["job_name"],
            leads_found=leads_found,
            lead_details=lead_details,
            contacted_count=contacted_count,
            include_new_leads=include_new_leads,
            include_contacted_leads=include_contacted_leads,
        )

    except Exception as e:
        print(f"[Digest] Error for {user_email}: {e}")
        if job_id:
            try:
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE jobs SET status = 'failed', updated_at = NOW() WHERE id = $1",
                        job_id,
                    )
            except Exception:
                pass


# ── DB helpers ─────────────────────────────────────────────────────────────

async def _fetch_lead_details(conn, job_id: int) -> list[dict]:
    """Return [{name, email, position}] for leads in this job — schema-aware."""
    try:
        col_rows = await conn.fetch(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'leads'
            """
        )
        cols = {r["column_name"] for r in col_rows}

        name_col = next(
            (c for c in ("name", "organization_name", "company_name", "full_name") if c in cols),
            None,
        )
        email_col    = "email" if "email" in cols else None
        position_col = next(
            (c for c in ("job_position", "position", "title", "job_title") if c in cols),
            None,
        )

        select_parts = [
            f"{name_col} AS name"         if name_col     else "NULL::text AS name",
            f"{email_col} AS email"       if email_col    else "NULL::text AS email",
            f"{position_col} AS position" if position_col else "NULL::text AS position",
        ]
        order_col = "created_at" if "created_at" in cols else "id"

        query = f"""
            SELECT {", ".join(select_parts)}
            FROM leads
            WHERE job_id = $1
            ORDER BY {order_col} ASC
            LIMIT 50
        """
        rows = await conn.fetch(query, job_id)

        results = []
        for r in rows:
            email_clean = _flatten_email(r["email"])
            name_clean  = _clean_text(r["name"], default="Unknown")
            pos_clean   = _clean_text(r["position"], default="—")

            if name_clean == "Unknown" and not email_clean:
                continue

            results.append({
                "name":     name_clean,
                "email":    email_clean or "—",
                "position": pos_clean,
            })

        print(f"[Digest] Prepared {len(results)} lead rows for email")
        return results

    except Exception as e:
        print(f"[Digest] Could not fetch lead details: {e}")
        return []


async def _fetch_contacted_count(conn, job_id: int) -> int:
    """TC_11: Count leads marked as contacted for this specific job run."""
    try:
        col_rows = await conn.fetch(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'leads' AND column_name = 'marked'
            """
        )
        if not col_rows:
            print("[Digest] 'marked' column missing on leads table — returning 0")
            return 0

        result = await conn.fetchval(
            "SELECT COUNT(*) FROM leads WHERE job_id = $1 AND marked = true",
            job_id,
        )
        return result or 0
    except Exception as e:
        print(f"[Digest] Could not fetch contacted count: {e}")
        return 0


# ── Email dispatch ─────────────────────────────────────────────────────────

def _send_summary_email(
    to,
    job_id,
    job_name,
    leads_found,
    lead_details: list[dict],
    contacted_count,
    include_new_leads: bool,
    include_contacted_leads: bool,
):
    # ── Plain-text body ────────────────────────────────────────────────
    lines = []

    if include_new_leads:
        lines.append(f"New leads scraped this week: {leads_found}")
        lines.append("")
        if lead_details:
            for idx, lead in enumerate(lead_details, start=1):
                lines.append(f"{idx}. {lead['name']}")
                lines.append(f"   Email:    {lead['email']}")
                lines.append(f"   Position: {lead['position']}")
                lines.append("")
        else:
            lines.append("(No leads found this week.)")
            lines.append("")

    if include_contacted_leads:
        lines.append(f"Leads marked as contacted (this run): {contacted_count or 0}")

    # TC_13: both toggles OFF
    if not include_new_leads and not include_contacted_leads:
        content = (
            "⚠️  No content sections were selected for this digest.\n"
            "Open your Digest Settings and enable 'New leads summary' "
            "and/or 'Contacted leads summary' to receive lead content."
        )
    else:
        content = "\n".join(lines).strip()

    plain_body = f"""Hi there,

Your weekly lead digest is ready.

Job: {job_name}

{content}

Log in to review your leads:
{FRONTEND_URL}

—
Dynamic Lead Engine
"""

    html_body = _build_html_email(
        job_id=job_id,
        job_name=job_name,
        leads_found=leads_found,
        lead_details=lead_details,
        contacted_count=contacted_count,
        include_new_leads=include_new_leads,
        include_contacted_leads=include_contacted_leads,
    )

    send_email(
        to=to,
        subject="Your Weekly Leads Digest",
        body=plain_body,
        html_body=html_body,
    )
    print(f"[Digest] Email sent to {to}")


# ── HTML builder ───────────────────────────────────────────────────────────

def _build_html_email(
    job_id, job_name, leads_found, lead_details, contacted_count,
    include_new_leads: bool, include_contacted_leads: bool,
):
    new_leads_summary = ""
    leads_table_html  = ""

    # ── TC_9 / TC_10: New leads section ────────────────────────────────
    if include_new_leads:
        new_leads_summary = f"""
        <tr>
          <td style="padding:12px 0;border-bottom:1px solid #f0ede9;color:#726965;font-size:14px;">
            New leads scraped
          </td>
          <td style="padding:12px 0;border-bottom:1px solid #f0ede9;text-align:right;
                     font-size:14px;font-weight:600;color:#1d1816;">
            {leads_found}
          </td>
        </tr>
        """

        if lead_details:
            rows_html = ""
            for lead in lead_details:
                name     = lead.get("name") or "Unknown"
                email    = lead.get("email") or "—"
                position = lead.get("position") or "—"

                if "@" in email and "," not in email:
                    email_html = f'<a href="mailto:{email}" style="color:#ce673b;text-decoration:none;">{email}</a>'
                else:
                    email_html = email

                rows_html += f"""
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #f0ede9;
                             font-size:13px;color:#1d1816;vertical-align:top;width:34%;">
                    <strong>{name}</strong>
                  </td>
                  <td style="padding:14px 16px;border-bottom:1px solid #f0ede9;
                             font-size:13px;color:#1d1816;vertical-align:top;width:36%;
                             word-break:break-all;">
                    {email_html}
                  </td>
                  <td style="padding:14px 16px;border-bottom:1px solid #f0ede9;
                             font-size:13px;color:#726965;vertical-align:top;width:30%;">
                    {position}
                  </td>
                </tr>
                """

            leads_table_html = f"""
            <tr>
              <td style="padding:8px 40px 24px;">
                <p style="margin:0 0 12px;font-size:11px;letter-spacing:1.5px;
                          color:#726965;text-transform:uppercase;font-family:monospace;">
                  Lead Details
                </p>
                <table width="100%" cellpadding="0" cellspacing="0"
                       style="border:1px solid #e3e0dd;border-radius:6px;background:#ffffff;
                              border-collapse:collapse;">
                  <thead>
                    <tr style="background:#fbfaf9;">
                      <th align="left" style="padding:10px 16px;font-size:11px;
                                              letter-spacing:1px;color:#726965;
                                              text-transform:uppercase;border-bottom:1px solid #e3e0dd;
                                              font-family:monospace;font-weight:600;">Name</th>
                      <th align="left" style="padding:10px 16px;font-size:11px;
                                              letter-spacing:1px;color:#726965;
                                              text-transform:uppercase;border-bottom:1px solid #e3e0dd;
                                              font-family:monospace;font-weight:600;">Email</th>
                      <th align="left" style="padding:10px 16px;font-size:11px;
                                              letter-spacing:1px;color:#726965;
                                              text-transform:uppercase;border-bottom:1px solid #e3e0dd;
                                              font-family:monospace;font-weight:600;">Position</th>
                    </tr>
                  </thead>
                  <tbody>{rows_html}</tbody>
                </table>
              </td>
            </tr>
            """

    # ── TC_11 / TC_12: Contacted section ───────────────────────────────
    contacted_row = ""
    if include_contacted_leads:
        contacted_row = f"""
        <tr>
          <td style="padding:12px 0;color:#726965;font-size:14px;">
            Leads marked as contacted (this run)
          </td>
          <td style="padding:12px 0;text-align:right;font-size:14px;font-weight:600;color:#1d1816;">
            {contacted_count or 0}
          </td>
        </tr>
        """

    # ── TC_13: explicit no-content warning ─────────────────────────────
    if not include_new_leads and not include_contacted_leads:
        summary_body = """
        <tr>
          <td colspan="2"
              style="padding:24px 16px;font-size:14px;color:#1d1816;
                     background:#fdf3ec;border:1px solid #f0c9a9;border-radius:6px;
                     text-align:center;line-height:1.5;">
            <strong style="color:#ce673b;">⚠ No content sections selected</strong><br/>
            Open your Digest Settings and enable<br/>
            <em>New leads summary</em> or <em>Contacted leads summary</em><br/>
            to receive lead content in this digest.
          </td>
        </tr>
        """
    else:
        summary_body = new_leads_summary + contacted_row

    return f"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0"/>
  <title>Weekly Leads Digest</title>
</head>
<body style="margin:0;padding:0;background:#fbfaf9;font-family:'Inter',Arial,sans-serif;color:#1d1816;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#fbfaf9;padding:40px 0;">
    <tr>
      <td align="center">
        <table width="640" cellpadding="0" cellspacing="0"
               style="max-width:640px;width:100%;background:#ffffff;
                      border:1px solid #e3e0dd;border-radius:8px;overflow:hidden;">

          <!-- Header -->
          <tr>
            <td style="background:#1d1816;padding:32px 40px;">
              <p style="margin:0;font-size:11px;letter-spacing:2.4px;
                        color:#ce673b;text-transform:uppercase;font-family:monospace;">
                Weekly Digest
              </p>
              <h1 style="margin:12px 0 0;font-size:28px;font-weight:400;
                         color:#fbfaf9;line-height:1.15;">
                Your leads are ready.
              </h1>
            </td>
          </tr>

          <!-- Job name -->
          <tr>
            <td style="padding:28px 40px 0;">
              <p style="margin:0;font-size:11px;letter-spacing:1.5px;
                        color:#726965;text-transform:uppercase;font-family:monospace;">
                Job
              </p>
              <p style="margin:6px 0 0;font-size:18px;font-weight:500;color:#1d1816;">
                {job_name}
              </p>
            </td>
          </tr>

          <!-- Summary table -->
          <tr>
            <td style="padding:24px 40px 8px;">
              <table width="100%" cellpadding="0" cellspacing="0"
                     style="border:1px solid #e3e0dd;border-radius:6px;
                            padding:0 16px;background:#fbfaf9;">
                <tr>
                  <td colspan="2" style="padding:14px 0 4px;">
                    <p style="margin:0;font-size:11px;letter-spacing:1.5px;
                              color:#726965;text-transform:uppercase;font-family:monospace;">
                      Summary
                    </p>
                  </td>
                </tr>
                {summary_body}
              </table>
            </td>
          </tr>

          {leads_table_html}

          <!-- CTA button -->
          <tr>
            <td style="padding:0 40px 36px;">
              <a href="{FRONTEND_URL}"
                 style="display:inline-block;background:#1d1816;color:#fbfaf9;
                        text-decoration:none;padding:12px 24px;border-radius:4px;
                        font-size:14px;font-weight:500;">
                View your leads →
              </a>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding:20px 40px;border-top:1px solid #e3e0dd;">
              <p style="margin:0;font-size:12px;color:#726965;">
                Dynamic Lead Engine · Weekly digest
              </p>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


# ── Scheduler entry point ──────────────────────────────────────────────────

async def run_weekly_digests(pool):
    now = datetime.now()
    current_time = now.strftime("%H:%M")
    today = date.today()

    print(f"[Digest] Tick — {current_time}")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM digest_settings
            WHERE enabled = TRUE
              AND next_digest_date <= $1
              AND send_time = $2
            """,
            today,
            current_time,
        )

        if not rows:
            return

        print(f"[Digest] {len(rows)} digest(s) due at {current_time}")

        for row in rows:
            row_dict = dict(row)
            await run_digest_for_user(row_dict, pool)

            new_next = today + timedelta(days=7)
            await conn.execute(
                """
                UPDATE digest_settings
                SET next_digest_date = $1, updated_at = NOW()
                WHERE user_email = $2
                """,
                new_next,
                row_dict["user_email"],
            )
            print(f"[Digest] Next digest for {row_dict['user_email']} → {new_next}")