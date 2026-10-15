# usage: Rscript ricu_import.R <src: miiv|eicu|aumc> <data_dir (staging folder of file symlinks)>
suppressMessages(library(ricu))
args <- commandArgs(trailingOnly = TRUE); src <- args[1]; d <- normalizePath(args[2])
js <- jsonlite::fromJSON(system.file("extdata", "config", "data-sources.json", package = "ricu"), simplifyVector = FALSE)
cfg <- Filter(function(x) x$name == src, js)[[1]]
have <- sapply(cfg$tables, function(t) all(file.exists(file.path(d, unlist(t$files)))))
cat("ricu", as.character(packageVersion("ricu")), "| tables with raw files:", sum(have), "of", length(have), "\n")
if (any(!have)) cat("MISSING_TABLES", paste(names(cfg$tables)[!have], collapse = " "), "\n")
t0 <- Sys.time()
import_src(src, data_dir = d, tables = names(cfg$tables)[have], force = TRUE, verbose = TRUE)
cat("IMPORT_S", as.numeric(difftime(Sys.time(), t0, units = "secs")), "\n")
