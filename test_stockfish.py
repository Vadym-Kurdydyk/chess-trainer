## Python script to send games we got from the user to stockfish to analyze the game

from stockfish import Stockfish
import pandas as pd

import re

#For converting PGN to standard Algebraic notation
import io
import chess.pgn


def main():

    games = pd.read_csv("chess_games.csv")

    path = r"stockfish\stockfish-windows-x86-64-universal.exe"

    #probably will have to get actual pgn through regex
    
    #print(moves)
    #pattern = r"\]\s*([^\]]*)$"


    #Grab moves since they are separated by \n\n
    moves = games["pgn"].str.split(r'\n\s*\n', n=1).str[1] 
    moves = moves.str.strip()
   

    #Clean moves series from time signatures and trailing whitespaces
    moves = moves.str.replace(r'\s*\{[^}]+\}\s*', ' ', regex=True)
    moves = moves.str.replace(r'\s+', ' ', regex=True).str.strip()
    #print(moves)

    #Need to convert pgn to standard algebraic notation(use chess package to play out the game and then record it in algebraic notation)
    stockfish = Stockfish(path = path)

    ex_game = moves[0]


    #Parse PGN to UCI by playing out the games and recordign each move(make into a function later and apply to series using apply() method)
    pgn = io.StringIO(ex_game)
    game = chess.pgn.read_game(pgn)

    board = game.board()

    uci_moves = []
    for move in game.mainline_moves():
        uci_moves.append(move.uci())
        board.push(move)

    print("Parsed UCI Moves:", " ".join(uci_moves))

    #Verify if works
    stockfish.make_moves_from_start(uci_moves)
    print(stockfish.get_board_visual())
    #Work perfectly, stockfish engine gets the position perfectly, ill resume work on scaling tmrw



if __name__ == "__main__":
    main()