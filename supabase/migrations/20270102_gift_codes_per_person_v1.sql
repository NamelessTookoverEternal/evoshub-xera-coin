-- Free gift day: how many codes one person may use per day (set by the Owner in the console). Safe to run again.
ALTER TABLE gift_day_config
    ADD COLUMN IF NOT EXISTS codes_per_person INT NOT NULL DEFAULT 3 CHECK (codes_per_person BETWEEN 1 AND 20);

-- Each win by the same person on the same day takes its own number (1, 2, 3...). The unique index below stops
-- two requests sent at the same moment from both taking the same number, so nobody can pass the limit.
ALTER TABLE gift_codes ADD COLUMN IF NOT EXISTS win_no INT NOT NULL DEFAULT 1;
DROP INDEX IF EXISTS gift_codes_one_win_per_day;
CREATE UNIQUE INDEX IF NOT EXISTS gift_codes_win_slot
    ON gift_codes (gift_date, used_by, win_no) WHERE used_by IS NOT NULL;
