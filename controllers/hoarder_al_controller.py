import american_board as a
import enums as e
import game as g
from controller import Controller


class HoarderALController(Controller):
    """ Defines the behaviors of a controller that will hoard cards for the first 22 turn then take the longest route possible every turn until the game end"""

    def __init__(self):
        return

    # Receive the full game state and determine which tickets to keep
    def draw_tickets(self, drawn: list[a.Ticket], min_keep: int, gamestate: g.PlayerPerspectiveGameState) -> list[a.Ticket]:
        return drawn[:min_keep]


    # Receive the full game state and determine which action to do as the second draw
    def draw_trains(self, gamestate: g.PlayerPerspectiveGameState) -> g.Action:
        if gamestate.deck_left > 0:
            return e.DrawType.DECK
        elif len(gamestate.revealed_cards) > 0 and gamestate.revealed_cards[0] != e.Card.WILD:
            return 0
        else:
            return e.Pass.PASS

    # Receive the full game state and picks a random action to take
    def make_turn(self, gamestate: g.PlayerPerspectiveGameState) -> g.Action:
        if gamestate.turn_number < 22 or len(gamestate.my_hand) == 0:
            if gamestate.deck_left == 0:
                if len(gamestate.revealed_cards) == 0:
                    return e.Pass.PASS
                else:
                    return 0
            return e.DrawType.DECK
        else:
            all_routes = self._find_open_routes(gamestate)
            for length in range(6, 1, -1):
                length_list = all_routes[length]
                for rs in length_list:
                    if gamestate.player_turn in rs.claims.keys():
                        continue
                    for item in rs.claims.keys():
                        if rs.claims[item] is None:
                            cards = self._count_colors(gamestate, item)
                            if len(cards) >= rs.route.length:
                                return g.Claim(rs.route.start, rs.route.end, item, cards[:rs.route.length])
        return e.Pass.PASS

    def _find_open_routes(self, gamestate: g.PlayerPerspectiveGameState) -> dict[int, list[g.RouteState]]:
        to_return: dict[int, list[g.RouteState]] = dict()
        for i in range(1, 7):
            to_return[i] = list()
        for route in gamestate.routes:
            for item in route.claims.keys():
                if route.claims[item] is None and gamestate.player_turn not in route.claims.values() and route not in to_return.get(route.route.length):
                    to_return.get(route.route.length).append(route)
        return to_return


    def _count_colors(self, gamestate: g.PlayerPerspectiveGameState, color) -> list[e.Card]:
        count = []
        if color is None:
            my_cards_sorted = dict()
            most = 0
            to_use = None
            for color in e.Card:
                my_cards_sorted[color] = []
            for item in gamestate.my_hand:
                if item in my_cards_sorted.keys():
                    my_cards_sorted[item].append(item)
            for item in my_cards_sorted.keys():
                if to_use is None or most < len(my_cards_sorted[item]):
                    most = len(my_cards_sorted[item])
                    to_use = item
            return my_cards_sorted[to_use]

        for item in gamestate.my_hand:
            if item == color or item == e.Card.WILD:
                count.append(item)
        return count