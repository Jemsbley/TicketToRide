from typing import Protocol

import american_board as a
import game as g


class Controller(Protocol):
    """ Defines the expected behaviors of a controller of the game """

    # Receive the full game state and determine which tickets to keep
    def draw_tickets(self, drawn: list[a.Ticket], min_keep: int, gamestate: g.PlayerPerspectiveGameState) -> list[a.Ticket]: ...

    # Receive the full game state and determine which action to do as the second draw
    def draw_trains(self, gamestate: g.PlayerPerspectiveGameState) -> g.Action: ...

    # Receive the full game state and determine which action to take
    def make_turn(self, gamestate: g.PlayerPerspectiveGameState) -> g.Action: ...
