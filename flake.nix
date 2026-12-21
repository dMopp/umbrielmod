{
  description = "GTK4/libadwaita configuration editor for the Umbriel Wayland compositor";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  # Prebuilt packages from main and every release (.github/workflows/nix.yml).
  # Only trusted users can accept them here; the recommended system-wide
  # setup is in the README, "NixOS". tests/test_update_hint.py keeps both in step.
  nixConfig = {
    extra-substituters = [ "https://umbrielmod.cachix.org" ];
    extra-trusted-public-keys = [
      "umbrielmod.cachix.org-1:WMTTmNJ7smWSSSuYC3l/J760gSsqRrAzBpF+BenWFJU="
    ];
  };

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
      version = builtins.head (
        builtins.match ''.*__version__ = "([^"]+)".*'' (builtins.readFile ./umbrielmod/__init__.py)
      );
    in
    {
      packages = forAllSystems (pkgs: {
        umbrielmod = pkgs.python3Packages.buildPythonApplication {
          pname = "umbrielmod";
          inherit version;
          pyproject = true;
          src = self;

          build-system = [ pkgs.python3Packages.hatchling ];
          dependencies = with pkgs.python3Packages; [
            pygobject3
            tomlkit
          ];
          nativeBuildInputs = with pkgs; [
            wrapGAppsHook4
            gobject-introspection
          ];
          buildInputs = with pkgs; [
            gtk4
            libadwaita
            gdk-pixbuf
            gtksourceview5 # optional: syntax highlighting and line numbers in the raw editor
          ];
          nativeCheckInputs = [
            pkgs.python3Packages.pytestCheckHook
            pkgs.git
          ];

          # One wrapper with both the GApps and the Python environment;
          # git is needed for the shader catalogue and the docs update.
          # UMBRIELMOD_EXE: the Umbriel Test Drive starts exactly this UmbrielMod
          # in a test session, not whichever one comes first on PATH.
          dontWrapGApps = true;
          preFixup = ''
            makeWrapperArgs+=("''${gappsWrapperArgs[@]}" --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.git ]}
              --set UMBRIELMOD_EXE "$out/bin/umbrielmod")
          '';

          postInstall = ''
            install -Dm644 data/io.github.umbrielmod.desktop -t $out/share/applications
            install -Dm644 data/io.github.umbrielmod.svg -t $out/share/icons/hicolor/scalable/apps
            install -Dm644 data/io.github.umbrielmod.metainfo.xml -t $out/share/metainfo
          '';

          meta = {
            description = "GTK4/libadwaita configuration editor for the Umbriel Wayland compositor";
            homepage = "https://dmopp.github.io/umbrielmod/";
            license = pkgs.lib.licenses.mit;
            platforms = pkgs.lib.platforms.linux;
            mainProgram = "umbrielmod";
          };
        };
        default = self.packages.${pkgs.stdenv.hostPlatform.system}.umbrielmod;
      });

      # `nix flake check` builds the package, which runs the test suite
      # (pytestCheckHook) against this nixpkgs' GTK 4 and libadwaita.
      checks = forAllSystems (pkgs: {
        umbrielmod = self.packages.${pkgs.stdenv.hostPlatform.system}.umbrielmod;
      });

      overlays.default = final: _prev: {
        umbrielmod = self.packages.${final.stdenv.hostPlatform.system}.umbrielmod;
      };

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            (python3.withPackages (ps: [
              ps.pygobject3
              ps.tomlkit
              ps.pytest
            ]))
            gobject-introspection
            gtk4
            libadwaita
            gdk-pixbuf
            gtksourceview5
            git
            ruff
            shellcheck
          ];
          shellHook = ''
            export PYTHONPATH="$PWD''${PYTHONPATH:+:$PYTHONPATH}"
          '';
        };

        # The project website (website/): `nix develop .#website -c tools/website.py check`
        # builds it with Hugo and checks links and HTML (vnu); .github/workflows/pages.yml
        # runs the same. Versions come from flake.lock.
        website = pkgs.mkShell {
          packages = with pkgs; [
            hugo
            python3
            validator-nu
          ];
        };
      });
    };
}
