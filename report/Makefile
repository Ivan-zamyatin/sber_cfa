PYTHON ?= python3
export MPLCONFIGDIR := $(CURDIR)/build/mpl
export TEXINPUTS := .:build:
FLAGS = -no-shell-escape -halt-on-error -interaction=nonstopmode -output-directory=build

.PHONY: all figures pdf article
all: pdf

figures:
	mkdir -p build/mpl ../output/pdf
	$(PYTHON) analysis.py
	$(PYTHON) figures.py
	$(PYTHON) notebook_figures.py

article:
	pdflatex $(FLAGS) echo.tex
	biber --input-directory=build --output-directory=build echo
	pdflatex $(FLAGS) echo.tex
	pdflatex $(FLAGS) echo.tex
	grep -Eq 'Output written on .* \(16 pages[,)]' build/echo.log
	! grep -E 'Overfull|Missing character|undefined references|Empty bibliography' build/echo.log
	mkdir -p ../output/pdf
	cp build/echo.pdf ../output/pdf/

.PHONY: presentation
presentation:
	mkdir -p build/slides ../output/pdf
	pdflatex -no-shell-escape -halt-on-error -interaction=nonstopmode -output-directory=build/slides presentation.tex
	pdflatex -no-shell-escape -halt-on-error -interaction=nonstopmode -output-directory=build/slides presentation.tex
	grep -q '16 pages' build/slides/presentation.log
	! grep -E 'Overfull|Missing character|undefined references' build/slides/presentation.log
	cp build/slides/presentation.pdf ../output/pdf/

pdf: figures
	$(MAKE) article
	$(MAKE) presentation
