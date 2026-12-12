{
  description = "OpenCode Kubernetes runtime";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    dotfiles = {
      url = "github:skwig/dotfiles";
      flake = false;
    };
  };

  outputs =
    { nixpkgs, dotfiles, ... }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];

      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));

      # Use the upstream release while nixpkgs catches up.
      opencodeRelease =
        pkgs:
        let
          version = "2.5.1";
          artifact =
            {
              x86_64-linux = {
                arch = "x64";
                hash = "sha256-RPufs95hHJjqQqH1tfwBaVIET2mvr9OSuG+Ge2QpHe8=";
              };
              aarch64-linux = {
                arch = "arm64";
                hash = "sha256-avwblTEnOBUYCCYi4ziuxT1PEfSEDZnDEj47iEXyM3I=";
              };
            }
            .${pkgs.stdenv.hostPlatform.system};
        in
        pkgs.stdenv.mkDerivation {
          pname = "opencode";
          inherit version;
          src = pkgs.fetchurl {
            url = "https://opencode.ai/files/bin/${version}/opencode-linux-${artifact.arch}.tar.gz";
            inherit (artifact) hash;
          };
          sourceRoot = ".";
          nativeBuildInputs = [ pkgs.autoPatchelfHook ];
          dontConfigure = true;
          dontBuild = true;
          dontStrip = true;
          installPhase = ''
            runHook preInstall
            install -Dm755 opencode "$out/bin/opencode"
            runHook postInstall
          '';
        };
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          OPENCODE_DOTFILES_CONFIG = "${dotfiles}/opencode";

          packages = with pkgs; [
            (opencodeRelease pkgs)
            git
            gh
            openssh
            bash
            curl
            jq
            ripgrep
            findutils
            coreutils
            gnugrep
            gnused
            gawk
            direnv
            nix-direnv
            neovim
            lazygit
            yazi
          ];
        };
      });
    };
}
