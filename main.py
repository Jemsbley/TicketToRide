import time

import enums as e
from controllers.asap_long_controller import ASAPLongController
from controllers.hoarder_rand_controller import HoarderRandController
from controllers.rand_controller import RandController
from game import Game

wins = dict()
for item in e.PlayerColor:
    wins[item] = 0

winning_avg = 0
overall_avg = 0
avg_game_length = 0
before = time.time()
for i in range(1):
    game = Game()

    players = [
        RandController(),
        ASAPLongController(),
        HoarderRandController()
    ]

    winner = game.start(players)
    wins[winner] += 1

    # print("The winner is " + winner.name)
    # print(game.scores)
    allscores = 0
    for score in game.scores.values():
        allscores += score
    allscores /= len(game.scores.keys())
    overall_avg = ((allscores * i) + game.scores.get(winner)) / (i+1)
    winning_avg = ((winning_avg * i) + game.scores.get(winner)) / (i+1)
    avg_game_length = ((avg_game_length * i) + game.turn_number)/ (i+1)

    # tickets = 0
    # for count in game.tickets_incomplete.values():
    #     tickets += count
    # print(tickets)

after = time.time()
print("Time taken: " + str(after - before))
print("Average Winning Score: " + str(winning_avg))
print("Average Overall Score: " + str(overall_avg))
print("Average Game Length: " + str(avg_game_length))
print(wins)