package com.chesstrainer.web;

/**
 * One row of the games list, from the player's point of view.
 * A {@code record} is an immutable data class: Java generates the constructor, getters,
 * equals/hashCode and toString. Spring turns it into JSON automatically.
 */
public record GameSummary(
        String id,
        String url,
        String playerColor,     // "white" or "black"
        String opponent,
        Integer playerElo,
        Integer opponentElo,
        String result,          // "win", "draw" or "loss"
        String timeClass,       // bullet / blitz / rapid / daily
        String opening,
        long endTime,           // unix seconds
        Double accuracy,        // average move accuracy of the player, 0-100
        int blunders) {
}
