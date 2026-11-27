package com.chesstrainer.web;

import java.util.List;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * The REST API (the "controller" layer). Each method handles one URL and returns Java
 * objects, which Spring converts to JSON. The HTML pages in resources/static call these
 * URLs with fetch().
 *
 * <pre>
 * GET /api/stats            -> PlayerStats
 * GET /api/games?limit=50   -> list of GameSummary
 * GET /api/games/{id}       -> GameDetail, or 404 if the game doesn't exist
 * </pre>
 */
@RestController
@RequestMapping("/api")
public class GameController {

    private final GameRepository games;

    public GameController(GameRepository games) {
        this.games = games;
    }

    @GetMapping("/stats")
    public PlayerStats stats() {
        return games.stats();
    }

    @GetMapping("/games")
    public List<GameSummary> listGames(@RequestParam(defaultValue = "50") int limit) {
        return games.findRecentGames(Math.clamp(limit, 1, 500));
    }

    @GetMapping("/games/{id}")
    public ResponseEntity<GameDetail> getGame(@PathVariable String id) {
        return games.findGame(id)
                .map(game -> ResponseEntity.ok(new GameDetail(game, games.findMoves(id))))
                .orElse(ResponseEntity.notFound().build());
    }
}
