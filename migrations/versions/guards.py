from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("""CREATE TRIGGER upload_limit BEFORE INSERT ON jobs WHEN NEW.kind='Upload' AND
        (SELECT COUNT(*) FROM jobs WHERE channel=NEW.channel AND kind='Upload' AND state!='Cancelled'
         AND date(created,'+330 minutes')=date('now','+330 minutes')) >= (SELECT daily_limit FROM channels WHERE id=NEW.channel)
        BEGIN SELECT RAISE(ABORT,'Daily limit reached'); END""")
    op.execute("ALTER TABLE ideas ADD COLUMN planned TEXT")
    op.execute("ALTER TABLE ideas ADD COLUMN category TEXT")
