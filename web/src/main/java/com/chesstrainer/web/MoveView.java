package com.chesstrainer.web;

/**
 * One move of a game with Stockfish's verdict and (if generated) the coach's explanation.
 * Evaluations are in centipawns from the point of view of the side that moved.
 * Wrapper types (Integer, Double) are used where the value can be missing (SQL NULL).
 */
public record MoveView(
        int ply,                // 1 = white's first move
        int moveNumber,
        String color,
        String san,             // move in normal notation, e.g. "Nf3"
        String uci,             // same move as from/to squares, e.g. "g1f3" (used to draw arrows)
        String fenBefore,       // board position before the move
        Integer evalBefore,
        Integer evalAfter,
        Integer mateBefore,
        Integer mateAfter,
        String classification,  // best / good / inaccuracy / mistake / blunder
        String bestSan,
        String bestUci,
        String bestLine,
        Double accuracy,
        Double clock,           // seconds left after the move
        Double timeSpent,
        String explanation) {   // null when no explanation was generated
}
