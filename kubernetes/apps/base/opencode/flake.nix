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
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          OPENCODE_DOTFILES_CONFIG = "${dotfiles}/opencode";

          packages = with pkgs; [
            opencode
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
