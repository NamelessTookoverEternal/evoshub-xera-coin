-- ============================================================
-- Let users delete notifications. Additive, safe to re-run.
-- RUN: Supabase dashboard -> SQL Editor -> paste -> Run.
-- Soft delete: the row stays (so the same event is never notified again) but is hidden from the bell.
-- ============================================================
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_notifications_user_live ON notifications (user_id, id DESC) WHERE deleted_at IS NULL;
