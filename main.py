import time

import enums as e
from controllers.rand_controller import RandController
from game import Game

wins = dict()
for item in e.PlayerColor:
    wins[item] = 0

before = time.time()
for i in range(500):
    game = Game()

    players = [
        RandController(),
        RandController()
    ]

    winner = game.start(players)
    wins[winner] += 1

    # print("The winner is " + winner.name)
    # print(game.scores)
after = time.time()
print("Time taken: " + str(after - before))
print(wins)