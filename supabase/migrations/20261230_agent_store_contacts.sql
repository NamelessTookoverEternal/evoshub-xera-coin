-- Agent store support contacts (shown in the store's support popup). Safe to run again.
ALTER TABLE users ADD COLUMN IF NOT EXISTS store_whatsapp text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS store_phone    text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS store_email    text;
NOTIFY pgrst, 'reload schema';
