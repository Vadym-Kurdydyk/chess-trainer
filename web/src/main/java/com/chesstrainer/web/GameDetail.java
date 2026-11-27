package com.chesstrainer.web;

import java.util.List;

/** Everything the game page needs: the summary plus every move. */
public record GameDetail(GameSummary game, List<MoveView> moves) {
}
