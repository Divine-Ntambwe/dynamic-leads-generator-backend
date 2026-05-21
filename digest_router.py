import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import date, timedelta
from auth import verify_token, get_db

router = APIRouter(prefix="/digest", tags=["digest"])


class DigestSettings(BaseModel):
    enabled: bool = True
    recipient_email: Optional[str] = None
    send_time: Optional[str] = None
    job_id: Optional[int] = None
    new_leads: bool = True
    contacted_leads: bool = False


def _parse_job_details(raw):
    """Normalise the jobs.job_details JSON column into a flat dict."""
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


@router.get("/settings")
async def get_digest_settings(
    username: str = Depends(verify_token),
    conn=Depends(get_db),
):
    row = await conn.fetchrow(
        "SELECT * FROM digest_settings WHERE user_email = $1", username
    )
    return dict(row) if row else {}


@router.post("/settings")
async def save_digest_settings(
    body: DigestSettings,
    username: str = Depends(verify_token),
    conn=Depends(get_db),
):
    # ── Fetch the source job (we need job_details for derived columns) ──
    job_row = None
    extra   = {}
    if body.job_id:
        job_row = await conn.fetchrow(
            """
            SELECT name, lead_type, target_leads, job_details
            FROM jobs
            WHERE id = $1 AND user_email = $2
            """,
            body.job_id, username,
        )
        if not job_row:
            raise HTTPException(status_code=404, detail="Job not found")
        extra = _parse_job_details(job_row["job_details"])

    # Default to 08:00 if user didn't set a time
    send_time = body.send_time if body.send_time else "08:00"

    # Default recipient to sign-in email if left blank
    recipient = body.recipient_email if body.recipient_email else username

    # TC_14 / TC_15: Only set next_digest_date on first save (INSERT).
    # On UPDATE we preserve the existing schedule so a settings edit doesn't
    # silently push the digest out by another 7 days.
    next_date = date.today() + timedelta(days=7)

    # Derived display columns (from job_details JSON)
    derived_location  = extra.get("location")  if job_row else None
    derived_job_title = extra.get("job_title") if job_row else None

    await conn.execute(
        """
        INSERT INTO digest_settings (
            user_email, enabled, recipient_email, send_time,
            job_id, job_name, new_leads, contacted_leads,
            location, lead_type, job_title, target_leads,
            next_digest_date, updated_at
        ) VALUES (
            $1, $2, $3, $4,
            $5, $6, $7, $8,
            $9, $10, $11, $12,
            $13, NOW()
        )
        ON CONFLICT (user_email) DO UPDATE SET
            enabled         = EXCLUDED.enabled,
            recipient_email = EXCLUDED.recipient_email,
            send_time       = EXCLUDED.send_time,
            job_id          = EXCLUDED.job_id,
            job_name        = EXCLUDED.job_name,
            new_leads       = EXCLUDED.new_leads,
            contacted_leads = EXCLUDED.contacted_leads,
            location        = EXCLUDED.location,
            lead_type       = EXCLUDED.lead_type,
            job_title       = EXCLUDED.job_title,
            target_leads    = EXCLUDED.target_leads,
            -- Preserve the existing next_digest_date so repeated saves
            -- don't reset the weekly schedule. Only reset it when the
            -- send_time changes (user intentionally rescheduled).
            next_digest_date = CASE
                WHEN digest_settings.send_time IS DISTINCT FROM EXCLUDED.send_time
                THEN EXCLUDED.next_digest_date
                ELSE digest_settings.next_digest_date
            END,
            updated_at      = NOW()
        """,
        username,
        body.enabled,
        recipient,
        send_time,
        body.job_id,
        job_row["name"] if job_row else None,
        body.new_leads,
        body.contacted_leads,
        derived_location,
        job_row["lead_type"] if job_row else None,
        derived_job_title,
        job_row["target_leads"] if job_row else 0,
        next_date,
    )

    # TC_14: Return the actual stored next_digest_date so the frontend
    # can display the correct badge value.
    stored = await conn.fetchrow(
        "SELECT next_digest_date FROM digest_settings WHERE user_email = $1",
        username,
    )
    actual_next = stored["next_digest_date"] if stored else next_date

    return {
        "message": "Digest settings saved",
        # TC_14: success response the frontend uses to show "Saved!" confirmation
        "success": True,
        "next_digest_date": actual_next.isoformat(),
    }


@router.post("/send-now")
async def send_digest_now(
    username: str = Depends(verify_token),
    conn=Depends(get_db),
):
    row = await conn.fetchrow(
        "SELECT * FROM digest_settings WHERE user_email = $1", username
    )
    if not row:
        raise HTTPException(
            status_code=404,
            detail="No digest settings found. Save settings first.",
        )

    import auth  # ← import here to avoid circular imports
    from jobs.digest_jobs import run_digest_for_user
    await run_digest_for_user(dict(row), auth.pool)  # ← pass auth.pool
    return {"message": "Digest triggered successfully", "success": True}