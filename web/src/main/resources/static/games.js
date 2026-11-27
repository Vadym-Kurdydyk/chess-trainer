// Games page: ask the Java API for data, then build the page from it.

// Small helper: create an element with text (textContent never runs HTML, so it's safe).
function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

async function loadStats() {
    const stats = await (await fetch("/api/stats")).json();
    document.getElementById("subtitle").textContent = `Games of ${stats.username}`;

    const tiles = [
        [stats.games, "games analysed"],
        [`${stats.wins} / ${stats.draws} / ${stats.losses}`, "wins / draws / losses"],
        [stats.avgAccuracy + "%", "average accuracy"],
        [stats.blundersPer100Moves, "blunders per 100 moves"],
    ];
    const box = document.getElementById("stats");
    for (const [value, label] of tiles) {
        const tile = el("div", null, "panel stat");
        tile.append(el("div", value, "value"), el("div", label, "label"));
        box.append(tile);
    }
}

async function loadGames() {
    const games = await (await fetch("/api/games?limit=200")).json();
    const body = document.getElementById("games");

    for (const g of games) {
        const row = document.createElement("tr");
        const date = new Date(g.endTime * 1000).toLocaleDateString();
        row.append(
            el("td", date),
            el("td", g.playerColor),
            el("td", `${g.opponent} (${g.opponentElo ?? "?"})`),
            el("td", g.result, g.result),
            el("td", g.opening ?? ""),
            el("td", g.accuracy === null ? "" : g.accuracy + "%"),
            el("td", g.blunders),
        );
        // Clicking a row opens the game page with ?id=... in the URL
        row.addEventListener("click", () => {
            location.href = "game.html?id=" + encodeURIComponent(g.id);
        });
        body.append(row);
    }
}

loadStats();
loadGames();
