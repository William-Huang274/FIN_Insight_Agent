FROM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /build
COPY pom.xml .
COPY src/main ./src/main
# Preserve completed downloads across short registry outages. Retry transfer errors only.
RUN --mount=type=cache,target=/root/.m2/repository,sharing=locked \
    set -eu; \
    for delay in 0 15 45; do \
        if [ "$delay" -gt 0 ]; then echo "Retrying Maven transfer in $delay seconds"; sleep "$delay"; fi; \
        if mvn -B -ntp -U -DskipTests package > /tmp/build.log 2>&1; then \
            cat /tmp/build.log; exit 0; \
        fi; \
        cat /tmp/build.log; \
        grep -Eiq 'Could not transfer artifact|Failed to transfer' /tmp/build.log && \
        grep -Eiq 'Too Many Requests|status code: (429|50[0234])|[Tt]imed out|Connection reset' /tmp/build.log || exit 1; \
    done; exit 1

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /build/target/business-service-0.1.0.jar ./service.jar
USER 10001:10001
ENTRYPOINT ["java", "-jar", "/app/service.jar"]
