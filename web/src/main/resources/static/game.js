// Game page: load one game from GET /api/games/{id}, draw the board and the move list.

const PIECES = { k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" };
let game = null;        // the JSON from the API
let current = 0;        // index of the selected move

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

// Turn the board part of a FEN string into an 8x8 array (row 0 = rank 8).
// "rnbqkbnr/pppppppp/8/..." : letters are pieces (upper case = white), digits = empty squares.
function parseFen(fen) {
    return fen.split(" ")[0].split("/").map(row => {
        const squares = [];
        for (const ch of row) {
            if (/\d/.test(ch)) squares.push(...Array(Number(ch)).fill(null));
            else squares.push(ch);
        }
        return squares;
    });
}

function squareName(file, rank) {              // file 0-7 -> a-h, rank 0-7 -> 1-8
    return "abcdefgh"[file] + (rank + 1);
}

function drawBoard(move) {
    const board = document.getElementById("board");
    board.replaceChildren();
    const rows = parseFen(move.fenBefore);
    const flip = game.game.playerColor === "black";    // show the player's side at the bottom
    const playedFrom = move.uci.slice(0, 2), playedTo = move.uci.slice(2, 4);
    const best = move.san !== move.bestSan && move.bestUci ? move.bestUci : "";

    for (let r = 0; r < 8; r++) {
        for (let f = 0; f < 8; f++) {
            const row = flip ? 7 - r : r, file = flip ? 7 - f : f;
            const name = squareName(file, 7 - row);
            const sq = el("div", null, "square " + ((row + file) % 2 === 0 ? "light" : "dark"));
            if (name === playedFrom || name === playedTo) sq.classList.add("played");
            if (best && (name === best.slice(0, 2) || name === best.slice(2, 4))) sq.classList.add("best");

            const piece = rows[row][file];
            if (piece) {
                const white = piece === piece.toUpperCase();
                sq.append(el("span", PIECES[piece.toLowerCase()], "piece " + (white ? "white" : "black")));
            }
            sq.title = name;
            board.append(sq);
        }
    }
}

// Evaluations come from the mover's side; show them from the player's side instead.
function evalText(cp, mate, moverIsPlayer) {
    if (mate !== null) {
        const yours = moverIsPlayer ? mate > 0 : mate < 0;
        return mate === 0 ? "checkmate" : (yours ? "you mate" : "you get mated") + ` in ${Math.abs(mate)}`;
    }
    if (cp === null) return "?";
    const v = (moverIsPlayer ? cp : -cp) / 100;
    return (v > 0 ? "+" : "") + v.toFixed(2);
}

function drawDetails(move) {
    const box = document.getElementById("details");
    box.replaceChildren();
    const mine = move.color === game.game.playerColor;
    const dots = move.color === "white" ? "." : "...";

    const title = el("h2", `${move.moveNumber}${dots} ${move.san} `);
    title.append(el("span", move.classification, "badge " + move.classification));
    box.append(title);

    box.append(el("p", `${mine ? "Your" : "Opponent's"} move · evaluation for you: ` +
        `${evalText(move.evalBefore, move.mateBefore, mine)} → ${evalText(move.evalAfter, move.mateAfter, mine)}`));
    if (move.bestSan && move.bestSan !== move.san) {
        box.append(el("p", `Engine's best: ${move.bestSan}   (line: ${move.bestLine ?? ""})`));
    }
    if (move.timeSpent !== null) {
        box.append(el("p", `Time spent: ${Math.round(move.timeSpent)}s, ${Math.round(move.clock)}s left`, "muted"));
    }
    if (move.explanation) {
        box.append(el("div", move.explanation, "explanation"));
    } else if (mine && ["mistake", "blunder", "inaccuracy"].includes(move.classification)) {
        box.append(el("p", "No coach explanation stored for this move yet " +
            "(run explain.py --store for this game).", "muted"));
    }
}

function drawMoveList() {
    const list = document.getElementById("moves");
    list.replaceChildren();
    game.moves.forEach((move, i) => {
        if (move.color === "white" || i === 0) list.append(el("div", move.moveNumber + ".", "num"));
        if (i === 0 && move.color === "black") list.append(el("div", "…"));   // game starting with black

        const cell = el("div", move.san, "move " + move.classification);
        if (i === current) cell.classList.add("selected");
        if (move.explanation) cell.append(el("span", " ●", "dot"));          // has an explanation
        cell.addEventListener("click", () => select(i));
        list.append(cell);
    });
}

function select(i) {
    current = Math.max(0, Math.min(game.moves.length - 1, i));
    const move = game.moves[current];
    drawBoard(move);
    drawDetails(move);
    drawMoveList();
}

async function load() {
    const id = new URLSearchParams(location.search).get("id");
    const response = await fetch("/api/games/" + encodeURIComponent(id));
    if (!response.ok) {
        document.getElementById("title").textContent = "Game not found";
        return;
    }
    game = await response.json();
    const g = game.game;
    document.getElementById("title").textContent = `vs ${g.opponent} — ${g.result}`;
    document.getElementById("subtitle").textContent =
        `${g.timeClass} · you played ${g.playerColor} · ${g.opening ?? ""} · accuracy ${g.accuracy ?? "?"}%`;

    // Start on the first explained move, else the player's worst one, else move 1.
    let start = game.moves.findIndex(m => m.explanation);
    if (start < 0) start = game.moves.findIndex(m => m.color === g.playerColor && m.classification === "blunder");
    select(Math.max(0, start));

    document.addEventListener("keydown", e => {
        if (e.key === "ArrowRight") select(current + 1);
        if (e.key === "ArrowLeft") select(current - 1);
    });
}

load();
