from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEARNER = "learner"
LEARNER_IDENTITY = "learner_identity"
IDENTITY_PROVIDER = postgresql.ENUM("google", name="identity_provider", create_type=False)

learner = sa.table(LEARNER, sa.column("telegram_user_id", sa.BigInteger()))


def upgrade() -> None:
    IDENTITY_PROVIDER.create(op.get_bind())
    op.create_table(
        LEARNER_IDENTITY,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("learner_id", sa.Integer(), nullable=False),
        sa.Column("provider", IDENTITY_PROVIDER, nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_learner_identity"),
        sa.ForeignKeyConstraint(
            ["learner_id"],
            ["learner.id"],
            name="fk_learner_identity_learner_id_learner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("provider", "subject", name="uq_learner_identity_provider_subject"),
    )
    op.create_index("ix_learner_identity_learner_id", LEARNER_IDENTITY, ["learner_id"])
    # A learner who signs in with Google has no Telegram id.
    op.alter_column(LEARNER, "telegram_user_id", existing_type=sa.BigInteger(), nullable=True)


def downgrade() -> None:
    # Restoring NOT NULL would need deleting every learner without a Telegram id and all of
    # their words, cards and journal; refuse instead and leave that choice to a person.
    without_telegram = op.get_bind().scalar(
        sa.select(sa.func.count()).select_from(learner).where(learner.c.telegram_user_id.is_(None))
    )
    if without_telegram:
        raise RuntimeError(
            f"{without_telegram} learner(s) have no telegram_user_id; "
            "move or delete them before downgrading below 0014"
        )
    op.alter_column(LEARNER, "telegram_user_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_table(LEARNER_IDENTITY)
    IDENTITY_PROVIDER.drop(op.get_bind())
