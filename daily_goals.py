"""The in-game daily activities, each one a goal for the goal loop."""
import random
from dataclasses import dataclass

import actions
import guild_dailies
import inventory_check
import mails
import peer_arena
import progress
import quest_board
import reward_retrieval
from errors import StepFailed
from goals import Goal, game_window
import activity_reward
import monster_extermination
import winutil

@dataclass
class DailyState:
    """What has been finished for one account today. 1 means done."""
    account: str
    inventory: int = 0
    retrieval: int = 0
    mail: int = 0
    peer_arena: int = 0
    guild: int = 0
    quest_board: int = 0
    activity: int = 0
    monster: int = 0

    @classmethod
    def load(cls, account):
        """The state of an account, with what was already recorded earlier today."""
        return cls(account, **progress.get(account))


class _InGameGoal(Goal):
    timeout = 900
    in_game = True   # lets the bot look for a stray pop-up before it gives this goal up
    key = ""   # name used in progress.py

    def __init__(self, daily):
        self.daily = daily

    def _window(self):
        hwnd = game_window()
        if hwnd is None:
            raise StepFailed("The game window was not found. Visible windows: "
                             + winutil.describe_windows())
        return hwnd

    def _record(self):
        """Saves the activity as finished, so later runs skip it."""
        if getattr(self.daily, self.key) == 1:
            progress.mark(self.daily.account, self.key)


class InventoryGoal(_InGameGoal):
    title = actions.INVENTORY
    key = "inventory"

    def is_done(self, bot):
        return self.daily.inventory == 1

    def step(self, bot):
        inventory_check.run(bot, self._window(), self.daily)
        self._record()


class RetrievalGoal(_InGameGoal):
    title = actions.EVENTS
    key = "retrieval"

    def is_done(self, bot):
        return self.daily.retrieval == 1

    def step(self, bot):
        reward_retrieval.run(bot, self._window(), self.daily)
        self._record()


class MailGoal(_InGameGoal):
    title = actions.MAILS
    key = "mail"

    def is_done(self, bot):
        return self.daily.mail == 1

    def step(self, bot):
        mails.run(bot, self._window(), self.daily)
        self._record()


class PeerArenaGoal(_InGameGoal):
    title = actions.PEER_ARENA
    key = "peer_arena"

    def is_done(self, bot):
        return self.daily.peer_arena == 1

    def step(self, bot):
        peer_arena.run(bot, self._window(), self.daily)
        self._record()


class GuildGoal(_InGameGoal):
    title = actions.GUILD
    key = "guild"
    timeout = 1500   # includes the long wait while the character plays the quests

    def is_done(self, bot):
        return self.daily.guild == 1

    def step(self, bot):
        guild_dailies.run(bot, self._window(), self.daily)
        self._record()


class QuestBoardGoal(_InGameGoal):
    title = actions.QUEST_BOARD
    key = "quest_board"
    timeout = 3000   # the five commissions can take a long time to play

    def is_done(self, bot):
        return self.daily.quest_board == 1

    def step(self, bot):
        quest_board.run(bot, self._window(), self.daily)
        self._record()


class ActivityGoal(_InGameGoal):
    title = actions.ACTIVITY
    key = "activity"

    def __init__(self, daily):
        super().__init__(daily)
        self.finished = False   # set once it ran, even when the reward was not available yet

    def is_done(self, bot):
        return self.finished or self.daily.activity == 1

    def step(self, bot):
        activity_reward.run(bot, self._window(), self.daily)
        self.finished = True
        self._record()


class MonsterGoal(_InGameGoal):
    title = actions.MONSTER
    key = "monster"

    def is_done(self, bot):
        return self.daily.monster == 1

    def step(self, bot):
        monster_extermination.run(bot, self._window(), self.daily)
        self._record()


FIRST_THREE = ("inventory", "retrieval", "mail")   # always done first, in any order
LAST = ("activity", "monster")                     # always the last two, in this order


def shuffled_order():
    """ORDER in a random sequence, for one account. The rules:
      - the first three are Inventory check, Retrieve from Events and Check and read mails, in any order;
      - the last two are always Activity reward and then Monster Extermination;
      - the ones between (Peer Arena, Quest Board, Guild Dailies) are in any order."""
    entries = {entry[0]: entry for entry in ORDER}
    opening = [entries[key] for key in FIRST_THREE]
    middle = [entry for entry in ORDER if entry[0] not in FIRST_THREE and entry[0] not in LAST]
    random.shuffle(opening)
    random.shuffle(middle)
    return opening + middle + [entries[key] for key in LAST]


# The order the goals are worked through for each account:
# (name in DailyState, goal, name for the log, name of a goal that must be done first or None).
ORDER = (
    ("inventory", InventoryGoal, "Inventory check", None),
    ("retrieval", RetrievalGoal, "Retrieve from Events", None),
    ("mail", MailGoal, "Check and read mails", None),
    ("peer_arena", PeerArenaGoal, "Peer Arena", None),
    ("quest_board", QuestBoardGoal, "Quest Board", None),
    ("guild", GuildGoal, "Guild Dailies", None),
    ("activity", ActivityGoal, "Activity reward", None),
    ("monster", MonsterGoal, "Monster Extermination", "activity"),
)