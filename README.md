# TicketToRide
Solving the board game Ticket To Ride by creating a full implementation of the game including rules and automating strategies to play against one another.

## TODO
In order to create more strategies it needs intelligent pathfinding.
- Implementation of A*(?) to determine the path to take to complete a route and then pivot if any of the edges get taken
Possible optimization may come from reserving the need to calculate longest route or ticket values by checking if it even matters before calculating. save the gamestate as a json for later so we can grab stats in the future

### New Strats
- Ticket maxxer
- Longest Route immediately
- Blocker
