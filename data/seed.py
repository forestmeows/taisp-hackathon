"""data/seed.py — demo data. Owner: Dev 2.
Run with: python -m data.seed  (recreates bot.db)"""


def seed() -> None:
    """Wipe and refill the database with demo data."""
    # TODO (Dev 2):
    #   - cohort events: Y3 Berkeley exchange, Y2S1 masterclass, ACI trip
    #   - ~10 public opportunities
    #   - 2 seniors (is_senior=True) linked to the Berkeley exchange / an internship
    #   - one demo user with a clustered "crunch" week
    raise NotImplementedError("TODO: Dev 2")


if __name__ == "__main__":
    seed()
