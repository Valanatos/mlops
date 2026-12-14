CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA IF NOT EXISTS agent AUTHORIZATION agent;
CREATE SCHEMA IF NOT EXISTS desk AUTHORIZATION desk;
SET ROLE desk;
CREATE TABLE IF NOT EXISTS accounts(space text, tenant text, body jsonb NOT NULL, PRIMARY KEY(space,tenant));
CREATE TABLE IF NOT EXISTS statuses(space text, service text, region text, body jsonb NOT NULL, PRIMARY KEY(space,service,region));
CREATE SEQUENCE IF NOT EXISTS ticket_seq START 1000;
CREATE TABLE IF NOT EXISTS tickets(
 space text, tid text, owner text NOT NULL, tenant text NOT NULL, body jsonb NOT NULL,
 proposal text, rev int, fingerprint text, PRIMARY KEY(space,tid), UNIQUE(owner,proposal,rev));
CREATE TABLE IF NOT EXISTS writes(owner text, key text, fingerprint text, tid text, PRIMARY KEY(owner,key));
CREATE TABLE IF NOT EXISTS audit(id bigserial PRIMARY KEY, rid text, owner text, name text, args jsonb,
 allowed bool, outcome text, stamp timestamptz DEFAULT now());
RESET ROLE;
SET ROLE agent;
CREATE TABLE IF NOT EXISTS documents(corpus text, doc text, v int, active bool, body jsonb,
 PRIMARY KEY(corpus,doc,v));
CREATE UNIQUE INDEX IF NOT EXISTS active_doc ON documents(corpus,doc) WHERE active;
CREATE TABLE IF NOT EXISTS chunks(corpus text, doc text, v int, chunk_id int, scope text, tenant text,
 passage text, vec public.vector(384), PRIMARY KEY(corpus,doc,v,chunk_id),
 FOREIGN KEY (corpus,doc,v) REFERENCES documents);
CREATE TABLE IF NOT EXISTS memories(owner text, id text UNIQUE, key text, v int, value text, deleted bool,
 PRIMARY KEY(owner,key));
CREATE TABLE IF NOT EXISTS embeddings(owner text,id text REFERENCES memories(id), v int, vec public.vector(384),
 PRIMARY KEY(id,v));
CREATE TABLE IF NOT EXISTS chats(id text PRIMARY KEY, owner text NOT NULL, epoch int DEFAULT 0);
CREATE TABLE IF NOT EXISTS requests(id text PRIMARY KEY,owner text,chat text REFERENCES chats(id), op text,
 key text, fingerprint text, state text, config text, data jsonb, created timestamptz DEFAULT now(),
 UNIQUE(owner,chat,op,key));
CREATE UNIQUE INDEX IF NOT EXISTS busy ON requests(chat) WHERE state='running' AND op='message';
CREATE TABLE IF NOT EXISTS messages(seq bigserial PRIMARY KEY,chat text REFERENCES chats(id),
 rid text UNIQUE REFERENCES requests(id), question text, answer text, refs jsonb, mem jsonb);
CREATE TABLE IF NOT EXISTS proposals(id text PRIMARY KEY,chat text REFERENCES chats(id),owner text,rev int,
 fingerprint text,body jsonb, state text,tid text);
CREATE UNIQUE INDEX IF NOT EXISTS active_proposal ON proposals(chat) WHERE state IN ('pending','sending');
RESET ROLE;
