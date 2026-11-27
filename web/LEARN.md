# Learning the Java backend in 3 days

The web app is deliberately small: **7 Java files, ~250 lines**. Python does the chess and AI
work and writes everything to `data/chess.db`; Java reads that database and serves it to the
browser as a REST API plus two static pages.

```
browser (index.html, game.html + JS)
   │  fetch("/api/games")            HTTP GET, JSON back
   ▼
GameController        @RestController   – maps URLs to methods        (controller layer)
   │  games.findRecentGames(50)
   ▼
GameRepository        @Repository       – runs SQL with JdbcTemplate  (data/repository layer)
   │  SELECT ... FROM games ...
   ▼
data/chess.db         SQLite file written by the Python scripts
```

Run it (from `web/`):

```
.\mvnw.cmd spring-boot:run      # then open http://localhost:8080
.\mvnw.cmd test                 # runs the 3 controller tests
.\mvnw.cmd package              # builds target/chess-trainer-web-0.1.0.jar
java -jar target\chess-trainer-web-0.1.0.jar
```

`mvnw` is the *Maven Wrapper*: it downloads the right Maven version on first use, so nobody
needs Maven installed. You need Java 17+ (Temurin 21 is installed).

Troubleshooting: `UnsupportedClassVersionError ... only recognizes class file versions up to
52.0` means the terminal is using the old Java 8 (52 = Java 8, 61 = Java 17, 65 = Java 21).
Open a new terminal (or restart the app it runs in) so it picks up the new PATH, or set it for
the current one: `$env:JAVA_HOME = 'C:\Program Files\Eclipse Adoptium\jdk-21.0.13.10002-hotspot'`.
The page at http://localhost:8080 only works while `spring-boot:run` is running.

---

## Day 1 – How a Spring Boot app starts and is configured

**Read:** `pom.xml`, `WebApplication.java`, `application.properties`, the four `record` files.

Concepts to be able to explain in your own words:

| Concept | Where you see it | One-line meaning |
|---|---|---|
| Maven / `pom.xml` | `pom.xml` | Build tool: declares dependencies, compiles, tests, packages a jar. |
| Starter | `spring-boot-starter-web` | One dependency that pulls in a coherent set (Tomcat, Spring MVC, Jackson). |
| Auto-configuration | `@SpringBootApplication` | Spring sees libraries on the classpath and configures them (e.g. a DataSource from `spring.datasource.*`). |
| Bean | every `@RestController`, `@Repository` | An object Spring creates once and manages. |
| Dependency injection | constructors of `GameController`, `GameRepository` | Spring passes needed beans into the constructor instead of the class creating them. Makes testing easy (pass a mock). |
| Externalized config | `application.properties`, `@Value("${chess.username}")` | Settings live outside the code; `${PORT:8080}` = env var with default. |
| Record | `GameSummary`, `MoveView`, ... | Immutable data class; Jackson turns it into JSON automatically. |
| Embedded server | log line "Tomcat started on port 8080" | The app *is* the server; no separate Tomcat install. |

**Do:** run the app, open `http://localhost:8080/api/stats` and `/api/games?limit=3` in the
browser and look at the JSON. Change `chess.username` or `server.port`, restart, see the effect.

## Day 2 – Controller and repository (HTTP, JSON, SQL)

**Read:** `GameController.java`, then `GameRepository.java`.

- `@RestController` + `@RequestMapping("/api")` + `@GetMapping("/games")` → URL routing.
- `@RequestParam(defaultValue = "50") int limit` → `?limit=10` in the URL.
- `@PathVariable String id` → the `{id}` part of `/games/{id}`.
- `ResponseEntity.ok(...)` / `ResponseEntity.notFound().build()` → control the HTTP status (200 vs 404).
- `Optional<GameSummary>` → "maybe a value"; `.map(...).orElse(...)` instead of null checks.
- `JdbcTemplate.query(sql, rowMapper, params...)` → runs SQL with `?` placeholders
  (**prepared statements**: values are never pasted into SQL, which prevents SQL injection).
- RowMapper lambda `(rs, rowNum) -> new MoveView(...)` → turns each SQL row into a Java object.
- `rs.getInt()` returns 0 for NULL, so `wasNull()` is used to get a real `null`.
- Streams in `stats()`: `games.stream().filter(g -> ...).count()`.
- Layering: controller = HTTP, repository = SQL. The controller never sees SQL.

**Do (exercise):** add `GET /api/games/{id}/blunders` that returns only the player's blunders.
Hint: reuse `findMoves(id)`, filter with a stream on `classification().equals("blunder")`
and on `color().equals(game.playerColor())`.

## Day 3 – Tests, build, and talking about it

**Read:** `src/test/.../GameControllerTest.java`, then `static/games.js` and `static/game.js`.

- `@WebMvcTest(GameController.class)` starts only the web layer (fast, no database).
- `@MockitoBean GameRepository` replaces the real repository with a Mockito mock;
  `when(games.findGame("g1")).thenReturn(Optional.of(GAME))` decides what it returns.
- `MockMvc` sends fake HTTP requests; `jsonPath("$.moves[0].san")` checks the JSON.
- The front end is plain JavaScript: `fetch("/api/games")` → `.json()` → build DOM elements.
  `textContent` (not `innerHTML`) is used so text from the database can never run as HTML (XSS).

**Do:** write a test for your Day 2 endpoint (copy `returnsGameWithMoves`), run `.\mvnw.cmd test`,
then `.\mvnw.cmd package` and run the jar.

---

## Interview cheat sheet

**"Walk me through the project."**
Python pulls my online games, runs Stockfish on every move, extracts verified facts (hanging
pieces, forks, missed mates) and a fine-tuned local LLM explains the mistakes. Everything goes
into SQLite. A small Spring Boot service exposes it as a REST API, and a static front end shows
the board, the engine's verdict and the explanation for each move.

**"Why JdbcTemplate and not JPA/Hibernate?"**
The schema is owned by the Python side and the app only reads with a few queries, so plain SQL
is simpler and more transparent. With a schema the Java side owned and lots of CRUD, I'd use
Spring Data JPA with entities and repositories.

**"Why constructor injection?"**
Dependencies are explicit and `final`, the object is always fully built, and in tests you can
just pass a mock to the constructor. Field injection with `@Autowired` hides dependencies.

**"What happens when a request comes in?"**
Tomcat receives it → Spring's DispatcherServlet finds the matching `@GetMapping` → arguments are
bound from the path/query → the method runs → the returned object is serialized to JSON by
Jackson → HTTP response.

**"How would you scale or improve it?"**
Move from SQLite to PostgreSQL (change the JDBC URL + driver), add pagination, cache stats,
add an endpoint that triggers new analysis, add integration tests with a test database
(`@SpringBootTest` + Testcontainers), containerize with Docker.

**Honest framing:** say you built the backend as a small service to learn Spring Boot, and
show that you understand every file. That lands better than claiming more than you did.
