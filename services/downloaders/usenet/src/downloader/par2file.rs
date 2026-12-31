//! PAR2 filename + tool-output parsing for *selective* volume download.
//!
//! The old worker downloaded **every** `.vol` PAR2 file whenever any segment
//! failed — often hundreds of MB of recovery data that was never needed.
//! SABnzbd instead asks the par2 tool how many recovery blocks are missing
//! and fetches only enough volumes to cover that deficit (`postproc.py`
//! re-add loop). par2cmdline encodes the block count of each volume in its
//! filename (`name.volSTART+COUNT.par2`), and prints the shortfall as
//! "You need N more recovery blocks to be able to repair." — both are stable
//! across par2cmdline versions, so no binary PAR2 packet parsing is needed.

use crate::models::processing::{Phase, Processing};

/// Number of recovery blocks a `.volSTART+COUNT.par2` volume provides.
/// e.g. `Show.S01.vol012+10.par2` → 10. Returns `None` for the base
/// `name.par2` (no `.vol` segment) or an unrecognized name.
pub fn recovery_blocks_in_volume(filename: &str) -> Option<u32> {
    let lower = filename.to_lowercase();
    if !lower.ends_with(".par2") {
        return None;
    }
    // Isolate the "volSTART+COUNT" token.
    let vol_pos = lower.rfind(".vol")?;
    let after = &lower[vol_pos + 4..];
    let token = after.strip_suffix(".par2").unwrap_or(after);
    let plus = token.find('+')?;
    let count: String = token[plus + 1..]
        .chars()
        .take_while(|c| c.is_ascii_digit())
        .collect();
    count.parse().ok().filter(|&n| n > 0)
}

/// Outcome of a single par2 verify/repair attempt, parsed from tool output.
#[derive(Debug, PartialEq, Eq)]
pub enum Par2Outcome {
    /// Files already correct — nothing to do.
    NotNeeded,
    /// Repair succeeded (or was possible and completed).
    Repaired,
    /// Repair needs this many more recovery blocks than are present.
    NeedMoreBlocks(u32),
    /// par2 failed for a reason extra blocks won't fix.
    Failed,
}

/// par2cmdline prints progress with carriage returns and results with newlines.
/// Parse both while the child runs, retaining neither names nor its entire log.
#[derive(Default)]
pub(super) struct Report {
    files: u32,
    checked: u32,
    verifying_sources: bool,
    repair_possible: bool,
    result: Option<Par2Outcome>,
}

impl Report {
    fn observe(&mut self, line: &str, processing: &Processing) {
        let line = line.trim();
        if let Some(count) = line
            .strip_prefix("There are ")
            .and_then(|s| s.split_once(" recoverable file"))
            .and_then(|(count, _)| count.parse().ok())
        {
            self.files = count;
        } else if line.starts_with("Verifying source files") {
            self.verifying_sources = true;
        } else if line.starts_with("Target:") {
            // "Scanning: x%" restarts for each file. Only count complete
            // checks against the number of source files announced by par2.
            if self.verifying_sources && self.checked < self.files {
                self.checked += 1;
                processing.set(Phase::Verifying {
                    progress: Some(100.0 * f64::from(self.checked) / f64::from(self.files)),
                });
            }
        } else if let Some(value) = line.strip_prefix("Repairing:") {
            if let Some(percent) = value
                .trim()
                .strip_suffix('%')
                .and_then(|s| s.parse::<f64>().ok())
                .filter(|p| (0.0..=100.0).contains(p))
            {
                processing.set(Phase::Repairing {
                    progress: Some(percent),
                });
            }
        } else if line.starts_with("Verifying repaired files")
            || line.starts_with("Scanning extra files")
        {
            self.verifying_sources = false;
            processing.set(Phase::Verifying { progress: None });
        } else if !line.is_empty() && !line.contains('"') {
            let text = line.to_ascii_lowercase();
            if text.starts_with("repair is not required")
                || text.starts_with("all files are correct")
            {
                self.result = Some(Par2Outcome::NotNeeded);
            } else if text.starts_with("repair complete")
                || text.starts_with("repaired successfully")
            {
                self.result = Some(Par2Outcome::Repaired);
            } else if text.starts_with("repair is possible") {
                self.repair_possible = true;
                processing.set(Phase::Repairing { progress: None });
            } else if let Some(n) = parse_blocks_needed(&text) {
                self.result = Some(Par2Outcome::NeedMoreBlocks(n));
            }
        }
    }

    pub(super) fn outcome(self, success: bool) -> Par2Outcome {
        match (self.result, success) {
            (Some(Par2Outcome::NeedMoreBlocks(n)), _) => Par2Outcome::NeedMoreBlocks(n),
            (_, false) => Par2Outcome::Failed,
            (Some(outcome), true) => outcome,
            (None, true) if self.repair_possible => Par2Outcome::Repaired,
            (None, true) => Par2Outcome::NotNeeded,
        }
    }

    pub(super) async fn read(
        mut reader: impl tokio::io::AsyncRead + Unpin,
        processing: &Processing,
    ) -> std::io::Result<Self> {
        use tokio::io::AsyncReadExt;
        let mut report = Self::default();
        let mut chunk = [0; 8192];
        let mut line = Vec::new();
        loop {
            let count = reader.read(&mut chunk).await?;
            for &byte in &chunk[..count] {
                match byte {
                    b'\r' | b'\n' => {
                        report.observe(&String::from_utf8_lossy(&line), processing);
                        line.clear();
                    }
                    _ if line.len() < 4096 => line.push(byte),
                    _ => {}
                }
            }
            if count == 0 {
                report.observe(&String::from_utf8_lossy(&line), processing);
                return Ok(report);
            }
        }
    }
}

fn parse_blocks_needed(line: &str) -> Option<u32> {
    let count = line
        .strip_prefix("you need ")?
        .split_once(" more recovery block")?
        .0;
    count.parse().ok().filter(|n| *n > 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_recovery_block_count_from_volume_name() {
        assert_eq!(
            recovery_blocks_in_volume("Show.S01E01.vol000+001.PAR2"),
            Some(1)
        );
        assert_eq!(
            recovery_blocks_in_volume("Show.S01E01.vol001+002.par2"),
            Some(2)
        );
        assert_eq!(recovery_blocks_in_volume("rls.vol12+100.par2"), Some(100));
        // Base par2 file has no .vol segment.
        assert_eq!(recovery_blocks_in_volume("rls.par2"), None);
        assert_eq!(recovery_blocks_in_volume("movie.mkv"), None);
    }

    fn classify_par2_output(lines: &str, success: bool) -> Par2Outcome {
        let progress = Processing::new();
        let mut report = Report::default();
        for line in lines.lines() {
            report.observe(line, &progress);
        }
        report.outcome(success)
    }

    #[tokio::test]
    async fn streams_verification_and_repair_progress_with_bounded_records() {
        let progress = Processing::new();
        let mut output = vec![b'x'; 8200];
        output.extend_from_slice(b"\nThere are 4 recoverable files and 0 other files.\nVerifying source files:\nScanning: 75.0%\rTarget: \"repair complete\" - damaged.\nScanning: 1.0%\r");
        let report = Report::read(&output[..], &progress).await.unwrap();
        assert_eq!(report.outcome(false), Par2Outcome::Failed);
        assert_eq!(
            progress.snapshot(),
            Phase::Verifying {
                progress: Some(25.0)
            }
        );
        let data = b"Repair is possible.\nRepairing: 52.3%\rRepairing: NaN%\rRepairing: 123%\rRepair complete.";
        let report = Report::read(&data[..], &progress).await.unwrap();
        assert_eq!(
            progress.snapshot(),
            Phase::Repairing {
                progress: Some(52.3)
            }
        );
        assert_eq!(report.outcome(true), Par2Outcome::Repaired);
    }

    #[test]
    fn classifies_par2_tool_output() {
        assert_eq!(
            classify_par2_output("All files are correct, repair is not required.", true),
            Par2Outcome::NotNeeded
        );
        assert_eq!(
            classify_par2_output("Repair is required.\nRepair complete.", true),
            Par2Outcome::Repaired
        );
        assert_eq!(
            classify_par2_output(
                "Repair is required.\nYou need 17 more recovery blocks to be able to repair.",
                false
            ),
            Par2Outcome::NeedMoreBlocks(17)
        );
        assert_eq!(
            classify_par2_output("Segmentation fault", false),
            Par2Outcome::Failed
        );
        // Exit 0, no recognized phrase → assume nothing was wrong.
        assert_eq!(classify_par2_output("", true), Par2Outcome::NotNeeded);
    }
}
