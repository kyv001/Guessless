{
  description = "Guessless DevShell";

  inputs = {
    nixpkgs.url = "https://channels.nixos.org/nixpkgs-unstable/nixexprs.tar.zst";
  };

  outputs = inputs: {
    devShells = builtins.mapAttrs (system: pkgs:
    let
      # manim 的 TeX 依赖：tinytex + manim-latex 两个自定义发行版的合集
      manimTex = pkgs.texliveInfraOnly.withPackages (ps: with ps; [
        # tinytex
        amsfonts amsmath atbegshi atveryend auxhook babel bibtex bigintcalc bitset
        booktabs cm dehyph dvipdfmx dvips ec epstopdf-pkg etex etexcmds etoolbox
        euenc everyshi fancyvrb filehook firstaid float fontspec framed geometry
        gettitlestring glyphlist graphics graphics-cfg graphics-def grffile
        helvetic hycolor hyperref hyph-utf8 iftex inconsolata infwarerr intcalc
        knuth-lib kvdefinekeys kvoptions kvsetkeys l3backend l3kernel l3packages
        latex latex-amsmath-dev latex-bin latex-fonts latex-tools-dev latexconfig
        latexmk letltxmacro lm lm-math ltxcmds lua-alt-getopt luahbtex
        lualatex-math lualibs luaotfload luatex mdwtools metafont mfware natbib
        pdfescape pdftex pdftexcmds plain psnfss refcount rerunfilecheck
        stringenc tex tex-ini-files times tipa tools unicode-data unicode-math
        uniquecounter url xcolor xetex xetexconfig xkeyval xunicode zapfding
        # manim-latex
        standalone everysel preview doublestroke setspace rsfs relsize ragged2e
        fundus-calligra microtype wasysym physics dvisvgm jknapltx wasy cm-super
        babel-english gnu-freefont mathastext cbfonts-fd
      ]);
    in {
      default = pkgs.mkShell {
        packages = with pkgs; [
          python314
          uv
          python314Packages.tkinter
          fish
          # for pygame
          wayland
          SDL2
          libxkbcommon
          libdecor
          libglvnd
          # for manim
          pkg-config
          cairo
          pango
          fontconfig
          manimTex
        ];

        shellHook = ''
          export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:${pkgs.lib.makeLibraryPath (with pkgs; [ wayland libdecor libxkbcommon libglvnd ])}
          echo "-- Entered DevShell --"
        '';
      };
    }) inputs.nixpkgs.legacyPackages;
  };
}
