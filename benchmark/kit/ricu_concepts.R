# usage: Rscript ricu_concepts.R <src> <data_dir> <outdir> <core|extra>
# core  = the 81 concepts loaded in the HiRID benchmark (crosswalk + SOFA components); this stage is timed
# extra = every other dictionary concept that has a source entry for <src> (native inventory)
suppressMessages({library(ricu); library(arrow)})
args <- commandArgs(trailingOnly = TRUE); src <- args[1]; d <- normalizePath(args[2]); od <- args[3]; mode <- args[4]
dir.create(od, showWarnings = FALSE, recursive = TRUE)
attach_src(src, data_dir = d)
core <- c('abx','adh_rate','age','alb','alp','alt','ast','be','bicar','bili','bili_dir','bnd','bun','ca','cai','ck','ckmb','cl','cort','crea','crp','dbp','death','dex','dobu_rate','egcs','epi_rate','esr','etco2','fgn','fio2','gcs','glu','hbco','height','hgb','hr','inr_pt','ins','k','lact','los_icu','lymph','map','mch','mchc','mcv','mech_vent','methb','mg','mgcs','na','neut','norepi_rate','pco2','ph','phos','plt','po2','ptt','rass','resp','sao2','sbp','sex','spo2','temp','tnt','urine','vgcs','wbc','weight','sofa','sofa_resp','sofa_coag','sofa_liver','sofa_cardio','sofa_cns','sofa_renal')
dict <- jsonlite::fromJSON(system.file("extdata", "config", "concept-dict.json", package = "ricu"), simplifyVector = FALSE)
cs <- if (mode == "core") core else setdiff(names(dict), core)
log <- data.frame()
for (cn in cs) {
  t0 <- Sys.time()
  x <- tryCatch(suppressWarnings(load_concepts(cn, src, interval = hours(1L), verbose = FALSE)), error = function(e) e)
  dt <- as.numeric(difftime(Sys.time(), t0, units = "secs"))
  if (inherits(x, "error")) {
    log <- rbind(log, data.frame(concept = cn, seconds = dt, rows = NA, stays = NA, id_col = "", time_col = "", error = substr(gsub("\n", " ", conditionMessage(x)), 1, 200)))
    next
  }
  df <- as.data.frame(x)
  for (j in names(df)) if (inherits(df[[j]], "difftime")) df[[j]] <- as.numeric(df[[j]], units = "hours")
  idc <- id_vars(x); tc <- if (is_ts_tbl(x) || is_win_tbl(x)) index_var(x) else ""
  write_parquet(df, file.path(od, paste0(cn, ".parquet")))
  log <- rbind(log, data.frame(concept = cn, seconds = dt, rows = nrow(df), stays = length(unique(df[[idc]])), id_col = idc, time_col = tc, error = ""))
  cat(cn, nrow(df), round(dt, 1), "\n")
}
write.csv(log, file.path(od, paste0("_load_log_", mode, ".csv")), row.names = FALSE)
