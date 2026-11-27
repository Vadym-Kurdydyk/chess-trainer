package com.chesstrainer.web;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * Entry point. {@code @SpringBootApplication} turns on three things:
 * <ul>
 *   <li>auto-configuration: Spring sees the libraries in pom.xml and sets them up
 *       (web server, database connection pool, JSON),</li>
 *   <li>component scanning: it finds our classes marked {@code @RestController},
 *       {@code @Repository}, ... in this package and creates one instance of each (a "bean"),</li>
 *   <li>configuration: this class can define extra beans if needed.</li>
 * </ul>
 */
@SpringBootApplication
public class WebApplication {

    public static void main(String[] args) {
        SpringApplication.run(WebApplication.class, args);
    }
}
