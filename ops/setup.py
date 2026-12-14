from nimbus.core import *
from psycopg import sql

def migrate():
    with db("postgres") as c:
        c.execute("SELECT pg_advisory_xact_lock(79485)")
        for role in ["agent","desk"]:
            if not one(c,"select 1 from pg_roles where rolname=%s",role):
                c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role),sql.Literal(env["PG_"+role.upper()])))
        c.execute(Path("ops/001.sql").read_text())

def seed(space="main"):
    fixture=json.loads(Path("data/service_state.json").read_text())
    assert fixture["identities"]==json.loads(Path("config/identities.json").read_text())
    with db("desk") as c:
        for a in fixture["accounts"]:
            c.execute("insert into accounts values (%s,%s,%s) on conflict do nothing",(space,a["tenant_id"],Jsonb(a)))
        for s in fixture["service_statuses"]:
            c.execute("insert into statuses values (%s,%s,%s,%s) on conflict do nothing",
                      (space,s["service_id"],s["region"],Jsonb(s)))
        for t in fixture["tickets"]:
            owner=f"{space}:{t['tenant_id']}:{t['user_id']}"
            c.execute("insert into tickets(space,tid,owner,tenant,body) values (%s,%s,%s,%s,%s) on conflict do nothing",
                      (space,t["ticket_id"],owner,t['tenant_id'],Jsonb(t)))
if __name__=="__main__":
    migrate()
    seed()
    from nimbus.search import index
    print(index())
