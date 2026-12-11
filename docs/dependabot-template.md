# Recommended `dependabot.yml`

Copy the entries a repository needs into `.github/dependabot.yml`, one per
ecosystem it uses, and delete the rest. Each entry checks weekly, groups its
updates into one pull request, and waits seven days after a release before
proposing it (`cooldown`). Security updates are not delayed by the cooldown.

```yaml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      github-actions: {patterns: ["*"]}
    commit-message: {prefix: ci, include: scope}

  - package-ecosystem: composer
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      composer: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}

  - package-ecosystem: npm
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      npm: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}

  - package-ecosystem: docker
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      docker: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}

  - package-ecosystem: docker-compose
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      docker-compose: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}

  - package-ecosystem: gomod
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      gomod: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}

  - package-ecosystem: pip
    directory: /
    schedule: {interval: weekly, day: friday}
    open-pull-requests-limit: 5
    cooldown: {default-days: 7}
    groups:
      pip: {patterns: ["*"]}
    commit-message: {prefix: build, include: scope}
```

## Notes

- **Directories.** `directory` is the folder that holds the manifest, lockfile,
  `Dockerfile` or compose file. When an ecosystem appears in more than one
  folder, use `directories` instead, for example
  `directories: ["/", "/tests/e2e"]`. Globs such as `"/actions/*"` work there.
- **Branches.** Dependabot reads this file from the default branch only. To
  keep a maintenance branch current, add a second entry for the same
  ecosystem with `target-branch`, for example `target-branch: 1.2.x`. A file
  on another branch has no effect.
- **Images.** `docker` and `docker-compose` update images pinned by digest as
  well as by tag. Write a pin as `image:tag@sha256:<digest>` so the update
  keeps the tag readable.
- **Shared workflows.** The `github-actions` entry also updates
  `Cacti/.github` workflow and action pins in the repository's workflows.
- **Major versions.** Grouping puts major updates in the same pull request.
  To review them separately, add `update-types: [minor, patch]` to the group.
