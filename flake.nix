# SPDX-License-Identifier: Apache-2.0
#
# Nix substrate for CompilerSutra AppFarm.
# Pins clang/gcc (and build tools) so a custom compiler derivation can enter
# the csfarm matrix via configs/toolchains/*.yaml — csfarm still owns recipes,
# flag overlays, functional tests, and result honesty.
#
#   nix flake check
#   nix develop
#   python3 scripts/emit_nix_toolchains.py
#   csfarm plan database/sqlite --toolchain nix-clang
{
  description = "CompilerSutra AppFarm — pinned toolchains for csfarm matrices";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-24.11";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems =
        f:
        nixpkgs.lib.genAttrs systems (
          system:
          f (
            import nixpkgs {
              inherit system;
            }
          )
        );
    in
    {
      packages = forAllSystems (pkgs: {
        # `nix build .#clang` → ./result (or --out-link) with bin/clang
        clang = pkgs.clang;
        gcc = pkgs.gcc;
        default = pkgs.clang;
        # Host tools many recipes need (xz/openssl/… configure) when /usr lacks them
        buildTools = pkgs.buildEnv {
          name = "csfarm-build-tools";
          paths = with pkgs; [
            autoconf
            automake
            libtool
            m4
            gettext
            pkg-config
            cmake
            gnumake
            gnum4
            perl
            tcl
            python3
            which
            file
            gnugrep
            gnused
            gnutar
            gzip
            bzip2
            xz
            nasm
            openssl
            pcre2
            zlib
          ];
          extraOutputsToInstall = [ "out" "dev" ];
        };
      });

      # Bridge into csfarm: python3 scripts/emit_nix_toolchains.py
      # writes configs/toolchains/generated/nix-{clang,gcc}.yaml with store paths.

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            python311
            python311Packages.pip
            cmake
            gnumake
            git
            curl
            clang
            gcc
            autoconf
            automake
            libtool
            pkg-config
          ];
          shellHook = ''
            echo "csfarm nix shell: clang=$(command -v clang) gcc=$(command -v gcc)"
            echo "Emit matrix toolchains: python3 scripts/emit_nix_toolchains.py"
          '';
        };
      });

      # Prove the substrate resolves. This is NOT the csfarm tier-1 matrix.
      checks = forAllSystems (pkgs: {
        clang-version = pkgs.runCommand "csfarm-clang-version" { nativeBuildInputs = [ pkgs.clang ]; } ''
          clang --version | tee "$out"
        '';
        gcc-version = pkgs.runCommand "csfarm-gcc-version" { nativeBuildInputs = [ pkgs.gcc ]; } ''
          gcc --version | tee "$out"
        '';
      });
    };
}
