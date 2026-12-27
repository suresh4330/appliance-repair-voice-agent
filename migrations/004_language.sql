-- NULL means the customer's language is not known yet. The agent then asks for it first.
ALTER TABLE customers ALTER COLUMN language DROP NOT NULL;
