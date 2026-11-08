#IDEAS:
# Upgrade getting logic to not reload all the games lsit when user ocassionalyl plays new game(caching)
import asyncio
from chess_com_api import ChessComClient
from datetime import datetime, timedelta
from chess_com_api.exceptions import NotFoundError, RateLimitError
import pandas as pd
from dataclasses import asdict
import pickle # Im tired of rerunning requests when trying to make sense of the output


async def get_recent_games(username: str):
    async with ChessComClient() as client:
        games = await client.get_player_current_games(username)

        for game in games:
            print(f"Game URL: {game.url}")
            print(f"White: {game.white.username}")
            print(f"Black: {game.black.username}")
            print(f"Time Control: {game.time_control}")
            print("---")


# async def main():
#     async with ChessComClient() as client:
#         # Get player profile
#         player = await client.get_player("twizie")
#         print(player)

        
#         # Get recent games
#         games = await client.get_archived_games(username="twizie",year=2026,month=11)
#         for game in games:
#             print(f"Game URL: {game.url}")
#             print(f"Time Control: {game.time_control}")

        



#asyncio.run(main())

async def get_games():

    #IDEA: add check about last_online to shorten the period of finding games(altough it is not as critical since finding games is relatively fast)
    joined=datetime(2022, 12, 8, 14, 7, 58)
    last_online=datetime(2026, 11, 8, 17, 21, 5)
    games = []
    print(joined.day)
    async with ChessComClient() as client:
        #Outer loop for years
        for i in range(joined.year, last_online.year+1): 
            
            for j in range(1,13):
        
                    #Inner loop for months
                    try:
                        #Write down every game that happeend, skip dates when no games were played omitting errors
                        games +=  await client.get_archived_games(username="twizie",year =i, month=j )
                        
                    except NotFoundError:
                         pass
        #print(timedelta(joined, last_online))
    chess_games = []
    for game in games:
         game_dict = asdict(game) 
         chess_games.append(game_dict)

    pickle.dump(chess_games, open("chess_games", 'wb')) # Dump list of my games into a pickle binary files to not relaod them

    #Write games to proper csv files
    df = pd.DataFrame(chess_games,columns = chess_games[0].keys())
    print(df.info())
    df.to_csv("chess_games.csv")
         
    


# def studying_games():
#     chess_games = pickle.load(open("chess_games", "rb"))

#     #print(chess_games[:2])

#     for game in chess_games:
#          #print(game)
#          print(type(game))
#          print(game.keys())
#           #pgn is just a very long string
#           #accuracies can be dropped as they are unavailable, as such can be computed by myself later

#          print(game["pgn"])


#          #df = pd.DataFrame(chess_games,columns = game.keys())
#          #print(df.info())
#          #df.to_csv("chess_games.csv")
#          break


async def main():
     get_games()


if __name__ == "__main__":
    asyncio.run(main())