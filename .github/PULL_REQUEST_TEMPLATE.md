## Summary

<!-- Briefly describe what this PR changes and why. -->

## Related Issue

<!-- Link any related issue, e.g. Closes #123 -->

## Testing

Describe what you tested and your environment:

- **Distro / Desktop / Session:** <!-- e.g. Fedora 45 / KDE Plasma 6 / Wayland -->
- **Live EVE Online client testing:** <!-- Yes (N clients) / No (offline only) -->

## Checklist

- [ ] `python3 -m py_compile podsight.py podsight_pkg/*.py tests/*.py` passes
- [ ] `python3 -m unittest discover -s tests -v` passes
- [ ] `bash -n` passes for any modified shell or packaging scripts
- [ ] `appstreamcli validate --no-net assets/podsight.metainfo.xml` passes (if metainfo was changed)
- [ ] Changes stay within CCP EULA boundaries (window previews and focus switching only)
- [ ] Documentation (`README.md`, `CODE_WALKTHROUGH.md`) updated if user-facing behavior or settings changed
