%{!?pkg_version:%define pkg_version 0.10.0}

Name:           podsight
Version:        %{pkg_version}
Release:        1%{?dist}
Summary:        Live thumbnail previews for multiboxing EVE Online on Linux

License:        MIT
URL:            https://github.com/arsin305/podsight
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3

Requires:       python3 >= 3.8
Requires:       python3-gobject
Requires:       gtk3
Requires:       libwnck3

Recommends:     wmctrl
Recommends:     xdotool
Recommends:     libayatana-appindicator-gtk3
Recommends:     gtk-layer-shell

%description
PodSight displays live floating thumbnail previews for running EVE Online
clients on Linux. Click a thumbnail to focus that client, drag to reposition,
zoom on hover, and switch windows with focus-only hotkeys.

Capture runs server-side via XComposite and XRender, working on X11 and
Wayland via XWayland with optional gtk-layer-shell overlays on KDE Plasma,
Sway, Hyprland, and other wlroots compositors.

%prep
%autosetup -n %{name}-%{version}

%build
# Pure Python application; no compilation step required.

%install
install -d -m 0755 %{buildroot}%{_bindir}
install -d -m 0755 %{buildroot}%{_datadir}/podsight/podsight_pkg
install -d -m 0755 %{buildroot}%{_datadir}/applications
install -d -m 0755 %{buildroot}%{_datadir}/icons/hicolor/scalable/apps
install -d -m 0755 %{buildroot}%{_datadir}/metainfo

install -m 0644 podsight.py %{buildroot}%{_datadir}/podsight/podsight.py
install -m 0644 podsight_pkg/*.py %{buildroot}%{_datadir}/podsight/podsight_pkg/
install -m 0755 packaging/podsight-launcher.sh %{buildroot}%{_bindir}/podsight
install -m 0644 assets/podsight.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/podsight.svg
install -m 0644 assets/podsight.metainfo.xml \
    %{buildroot}%{_datadir}/metainfo/io.github.arsin305.podsight.metainfo.xml

python3 -c '
import pathlib, sys
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
dst.write_text(src.read_text(encoding="utf-8").replace("@LAUNCHER@", "/usr/bin/podsight"), encoding="utf-8")
' assets/podsight.desktop %{buildroot}%{_datadir}/applications/podsight.desktop
chmod 0644 %{buildroot}%{_datadir}/applications/podsight.desktop

%check
# Compile from the build directory (not %%{buildroot}) so no buildroot-embedded
# .pyc files are packaged into the noarch RPM.
python3 -m py_compile podsight.py podsight_pkg/*.py
if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate %{buildroot}%{_datadir}/applications/podsight.desktop
fi

%files
%license LICENSE
%doc README.md
%{_bindir}/podsight
%{_datadir}/podsight/
%{_datadir}/applications/podsight.desktop
%{_datadir}/icons/hicolor/scalable/apps/podsight.svg
%{_datadir}/metainfo/io.github.arsin305.podsight.metainfo.xml

%changelog
* Wed Dec 23 2026 arsin305 <90162869+arsin305@users.noreply.github.com> - 0.10.0-1
- Release 0.10.0: multi-monitor Wayland mapping, KWin 6 D-Bus focus, border width, and pinned hotkeys

* Wed Dec 23 2026 arsin305 <90162869+arsin305@users.noreply.github.com> - 0.9.0-1
- Release 0.9.0: shared Wayland daemon, binary RGB IPC, live parity, and native packaging

* Tue Dec 22 2026 arsin305 <90162869+arsin305@users.noreply.github.com> - 0.8.0-1
- Initial native RPM spec for PodSight
