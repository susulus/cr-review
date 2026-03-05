{
  description = "cr-review — CodeRabbit code review CLI";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";

  outputs =
    { self, nixpkgs }:
    let
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs supportedSystems f;
    in
    {
      packages = forAllSystems (system: let
        pkgs = nixpkgs.legacyPackages.${system};
      in {
        cr-review = pkgs.python313.pkgs.buildPythonApplication {
          pname = "cr-review";
          version = "0.1.0";
          pyproject = true;

          src = ./.;

          build-system = [ pkgs.python313.pkgs.hatchling ];

          pythonImportsCheck = [ "cr_review" ];

          meta = {
            description = "Independent CodeRabbit code review CLI";
            mainProgram = "cr-review";
          };
        };

        default = self.packages.${system}.cr-review;
      });

      devShells = forAllSystems (system: let
        pkgs = nixpkgs.legacyPackages.${system};
      in {
        default = pkgs.mkShell {
          packages = [
            (pkgs.python313.withPackages (
              ps: with ps; [
                hatchling
                pytest
              ]
            ))
            pkgs.ruff
            pkgs.mypy
          ];
        };
      });
    };
}
