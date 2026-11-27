package com.chesstrainer.web;

/** Headline numbers shown at the top of the games page. */
public record PlayerStats(
        String username,
        int games,
        int wins,
        int draws,
        int losses,
        Double avgAccuracy,
        Double blundersPer100Moves) {
}
