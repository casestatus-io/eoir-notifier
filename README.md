# EOIR Notifier

Checks lists of cases stored in Google Sheets in EOIR and sends email digests with changes and deadlines.

> [!WARNING]
> **This project is currently closed for contributions.**
> It's open source for the sake of transparency and to help others who want to build similar tools,
> but it's built only for my own use. I currently don't have much time to do code reviews, thorough docs, etc.
> Unsupervised agent-written PRs will be closed without review, and even human PRs might have to wait.
> If you want to collaborate, feel free to email me.

## Development

Requires [mise](https://mise.jdx.dev/).

```
mise setup
mise install:js
mise dev         # http://localhost:8000, UI with HMR
```

Testing and linting:

```
mise test
mise lint
mise typecheck
```

Re-generate the frontend's API client:

```
mise types
```

## License

Copyright (C) Steven Loria. Licensed under the GNU Affero General Public
License, version 3 or later. See [LICENSE](LICENSE).
