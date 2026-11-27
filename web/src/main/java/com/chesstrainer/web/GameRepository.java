package com.chesstrainer.web;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import java.util.Optional;
import java.util.Set;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/**
 * All database access lives here (the "repository" layer).
 * It reads the SQLite file that the Python scripts fill, using plain SQL through
 * {@link JdbcTemplate}. The controller never writes SQL itself.
 */
@Repository
public class GameRepository {

    private static final Set<String> DRAWS =
            Set.of("agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient");

    // One query for game rows; the two sub-selects add the player's accuracy and blunder count.
    private static final String SUMMARY_SQL = """
            SELECT g.id, g.url, g.player_color, g.white, g.black, g.white_elo, g.black_elo,
                   g.white_result, g.black_result, g.time_class, g.opening, g.end_time,
                   (SELECT AVG(m.accuracy) FROM moves m
                     WHERE m.game_id = g.id AND m.color = g.player_color) AS accuracy,
                   (SELECT COUNT(*) FROM moves m
                     WHERE m.game_id = g.id AND m.color = g.player_color
                       AND m.classification = 'blunder') AS blunders
            FROM games g
            WHERE g.username = ? AND g.analyzed_depth IS NOT NULL
            """;

    private final JdbcTemplate jdbc;
    private final String username;

    // Constructor injection: Spring passes in the JdbcTemplate it configured from
    // application.properties, and the value of the chess.username setting.
    public GameRepository(JdbcTemplate jdbc, @Value("${chess.username}") String username) {
        this.jdbc = jdbc;
        this.username = username.toLowerCase();
    }

    public String username() {
        return username;
    }

    /** Most recent games first. */
    public List<GameSummary> findRecentGames(int limit) {
        return jdbc.query(SUMMARY_SQL + " ORDER BY g.end_time DESC LIMIT ?",
                (rs, rowNum) -> mapSummary(rs), username, limit);
    }

    /** One game, or empty if the id doesn't exist (the controller turns that into a 404). */
    public Optional<GameSummary> findGame(String id) {
        return jdbc.query(SUMMARY_SQL + " AND g.id = ?", (rs, rowNum) -> mapSummary(rs), username, id)
                .stream().findFirst();
    }

    /** Every move of a game, with the newest stored explanation for each move (if any). */
    public List<MoveView> findMoves(String gameId) {
        String sql = """
                SELECT m.*,
                       (SELECT e.text FROM explanations e
                         WHERE e.game_id = m.game_id AND e.ply = m.ply
                         ORDER BY e.created_at DESC LIMIT 1) AS explanation
                FROM moves m
                WHERE m.game_id = ?
                ORDER BY m.ply
                """;
        return jdbc.query(sql, (rs, rowNum) -> new MoveView(
                rs.getInt("ply"),
                rs.getInt("move_number"),
                rs.getString("color"),
                rs.getString("san"),
                rs.getString("uci"),
                rs.getString("fen_before"),
                intOrNull(rs, "eval_before"),
                intOrNull(rs, "eval_after"),
                intOrNull(rs, "mate_before"),
                intOrNull(rs, "mate_after"),
                rs.getString("classification"),
                rs.getString("best_san"),
                rs.getString("best_uci"),
                rs.getString("best_pv"),
                doubleOrNull(rs, "accuracy"),
                doubleOrNull(rs, "clock"),
                doubleOrNull(rs, "time_spent"),
                rs.getString("explanation")), gameId);
    }

    /** Totals over all analysed games. */
    public PlayerStats stats() {
        List<GameSummary> games = findRecentGames(Integer.MAX_VALUE);
        long wins = games.stream().filter(g -> g.result().equals("win")).count();
        long draws = games.stream().filter(g -> g.result().equals("draw")).count();

        // SUM(condition) counts the rows where the condition is true (SQLite: true = 1)
        String sql = """
                SELECT COUNT(*) AS moves, SUM(m.classification = 'blunder') AS blunders,
                       AVG(m.accuracy) AS accuracy
                FROM moves m JOIN games g ON g.id = m.game_id
                WHERE g.username = ? AND m.color = g.player_color
                """;
        return jdbc.queryForObject(sql, (rs, rowNum) -> {
            int moves = rs.getInt("moves");
            Double per100 = moves == 0 ? null : round1(100.0 * rs.getInt("blunders") / moves);
            Double accuracy = doubleOrNull(rs, "accuracy");
            return new PlayerStats(username, games.size(), (int) wins, (int) draws,
                    (int) (games.size() - wins - draws),
                    accuracy == null ? null : round1(accuracy), per100);
        }, username);
    }

    // --- helpers -----------------------------------------------------------------

    private GameSummary mapSummary(ResultSet rs) throws SQLException {
        boolean white = "white".equals(rs.getString("player_color"));
        String myResult = rs.getString(white ? "white_result" : "black_result");
        String result = "win".equals(myResult) ? "win" : DRAWS.contains(myResult) ? "draw" : "loss";
        Double accuracy = doubleOrNull(rs, "accuracy");
        return new GameSummary(
                rs.getString("id"),
                rs.getString("url"),
                rs.getString("player_color"),
                rs.getString(white ? "black" : "white"),
                intOrNull(rs, white ? "white_elo" : "black_elo"),
                intOrNull(rs, white ? "black_elo" : "white_elo"),
                result,
                rs.getString("time_class"),
                rs.getString("opening"),
                rs.getLong("end_time"),
                accuracy == null ? null : round1(accuracy),
                rs.getInt("blunders"));
    }

    // getInt() returns 0 for SQL NULL; wasNull() tells us it was really missing.
    private static Integer intOrNull(ResultSet rs, String column) throws SQLException {
        int value = rs.getInt(column);
        return rs.wasNull() ? null : value;
    }

    private static Double doubleOrNull(ResultSet rs, String column) throws SQLException {
        double value = rs.getDouble(column);
        return rs.wasNull() ? null : value;
    }

    private static double round1(double value) {
        return Math.round(value * 10) / 10.0;
    }
}
