"""Shared constants for admin and referral domains."""

VALID_ROLES = {"admin", "distributor", "shopkeeper", "owner"}

# Existing deployments used "owner" for the shopkeeper role; normalize for rewards logic.
ROLE_ALIAS = {
    "owner": "shopkeeper",
}

REWARD_CASH = "cash"
REWARD_FREE_DAY = "free_day"
REWARD_NONE = "none"

REFERRAL_REWARD_TYPES = {REWARD_CASH, REWARD_FREE_DAY, REWARD_NONE}
