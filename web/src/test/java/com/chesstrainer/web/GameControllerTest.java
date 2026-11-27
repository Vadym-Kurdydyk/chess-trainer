package com.chesstrainer.web;

import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

/**
 * Tests the controller on its own: {@code @WebMvcTest} starts only the web layer, and the
 * repository is replaced by a Mockito mock, so no database is needed.
 */
@WebMvcTest(GameController.class)
class GameControllerTest {

    @Autowired
    private MockMvc mvc;            // sends fake HTTP requests to the controller

    @MockitoBean
    private GameRepository games;   // fake repository; we decide what it returns

    private static final GameSummary GAME = new GameSummary("g1", "url", "white", "opponent",
            400, 420, "win", "rapid", "Italian Game", 1_700_000_000L, 81.5, 2);

    @Test
    void listsGames() throws Exception {
        when(games.findRecentGames(50)).thenReturn(List.of(GAME));

        mvc.perform(get("/api/games"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value("g1"))
                .andExpect(jsonPath("$[0].result").value("win"));
    }

    @Test
    void returnsGameWithMoves() throws Exception {
        MoveView move = new MoveView(1, 1, "white", "e4", "e2e4", "startpos", 30, 35, null, null,
                "best", "e4", "e2e4", "1. e4 e5", 100.0, 598.0, 2.0, null);
        when(games.findGame("g1")).thenReturn(Optional.of(GAME));
        when(games.findMoves("g1")).thenReturn(List.of(move));

        mvc.perform(get("/api/games/g1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.game.opponent").value("opponent"))
                .andExpect(jsonPath("$.moves[0].san").value("e4"));
    }

    @Test
    void unknownGameIs404() throws Exception {
        when(games.findGame("nope")).thenReturn(Optional.empty());

        mvc.perform(get("/api/games/nope")).andExpect(status().isNotFound());
    }
}
