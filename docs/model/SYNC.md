# Which commit of main the model reflects

The model in this folder describes the repository at:

    main 69ed700 (Merge pull request #13 from xTomWray/feature/hardening)

Research pull requests do not edit the model. The PrettyView agent merges `main` into the
`prettyview` branch, regenerates `Config.sysml`, updates the model for what was merged, re-renders
the figures and changes the commit above, in one commit.
