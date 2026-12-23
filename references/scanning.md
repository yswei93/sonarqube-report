# Running the scans

Scan each state in its own `git worktree`, so the user's checkout is not touched and no local edits get into the result. Compile first: without class files the Java rules find much less, and the two states would not be comparable.

## Maven

```bash
SONAR_TOKEN=$(tr -d '\n' < <token-file>) mvn -DskipTests compile \
  org.sonarsource.scanner.maven:sonar-maven-plugin:sonar \
  -Dsonar.host.url=<server> -Dsonar.projectKey=<key> -Dsonar.projectName=<name> \
  -Dsonar.projectVersion="baseline-a1b2c3d"
```

**Projects on Java 8 or 11.** The scanner itself needs a newer Java (17 or later) than the project. Compile with the project's JDK, then run only the `sonar` goal with a newer `JAVA_HOME`, adding `-Dsonar.java.jdkHome=<project JDK>` and `-Dsonar.java.source=1.8`.

## Other projects

`sonar-scanner` with a `sonar-project.properties` (`sonar.projectKey`, `sonar.sources`, and `sonar.java.binaries` for Java), and the token in `SONAR_TOKEN`. If that file already has a token written in it, tell the user: it should be revoked and moved out of the repository.

## Keep the two scans comparable

- Same server version, same quality profile, same `sonar.exclusions`. An upgrade between the scans brings new rules, and the difference is then not only the code.
- Give each scan its own `sonar.projectVersion`: the server uses it to decide what "new code" is.
- Excluding bundled libraries (`**/ckeditor/**`, `**/*.min.js`) is reasonable, in both scans.

## After a scan

The scanner uploads, then the server works through the results for up to a few minutes. A snapshot taken too early still shows the previous scan. Check that the "analysis of" time printed by `snapshot.py` is later than the scan, and wait if it is not.

The scanner leaves `.sonar/`, `.scannerwork/` or `target/sonar/` in the project. Do not commit them.

## Common failures

| What you see | Cause |
|---|---|
| 401 | Token expired, revoked, or from another server |
| 403 when scanning | The token cannot analyse this project or create a new one |
| 403 on some read calls | Normal for an analysis token: history, hotspots and version need more rights. `snapshot.py` works without them and says what is missing |
| `UnsupportedClassVersionError`, or a message about the Java version | The scanner runs on the project's old JDK; see above |
| Far fewer Java issues than expected | Not compiled, or `sonar.java.binaries` points at the wrong folder |
