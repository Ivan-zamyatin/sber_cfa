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

pdf: figures
	$(MAKE) article
	set -e; for job in presentation defense; do \
		xelatex $(FLAGS) $$job.tex; \
		biber --input-directory=build --output-directory=build $$job; \
		xelatex $(FLAGS) $$job.tex; \
		xelatex $(FLAGS) $$job.tex; \
	done
	grep -q 'Output written on .* (11 pages)' build/presentation.log
	grep -q 'Output written on .* (4 pages)' build/defense.log
	! grep -E 'Overfull|Missing character|undefined references|Empty bibliography' build/echo.log build/presentation.log build/defense.log
	cp build/echo.pdf build/presentation.pdf build/defense.pdf ../output/pdf/
