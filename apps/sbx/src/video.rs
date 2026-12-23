use std::{fs::File, io::Read, path::Path};

// Utility functions
pub fn its_a_video(path: &Path) -> bool {
    match infer::get_from_path(path) {
        Ok(Some(kind)) => {
            if kind.matcher_type() == infer::MatcherType::Video {
                true
            } else if is_webm(path) {
                println!("Detected video: WebM (manual signature check)");
                true
            } else {
                println!(
                    "Rejected: Not a video. Detected type: {} ({})",
                    kind.mime_type(),
                    kind.extension()
                );
                false
            }
        }

        Ok(None) => {
            if is_webm(path) {
                println!("Detected video: WebM (manual signature check)");
                true
            } else {
                println!("Rejected: Could not identify file type from its contents.");
                false
            }
        }

        Err(e) => {
            println!("Rejected: Could not read file: {}", e);
            false
        }
    }
}

/// Manually identify WebM using its EBML header and DocType.
fn is_webm(path: &Path) -> bool {
    let mut file = match File::open(path) {
        Ok(file) => file,
        Err(_) => return false,
    };

    // Read only the first 4 KB.
    let mut buffer = [0u8; 4096];

    let n = match file.read(&mut buffer) {
        Ok(n) => n,
        Err(_) => return false,
    };

    let data = &buffer[..n];

    // EBML header signature: 1A 45 DF A3
    if data.len() < 4 || data[..4] != [0x1A, 0x45, 0xDF, 0xA3] {
        return false;
    }

    // Find DocType element: 42 82
    let mut i = 4;

    while i + 3 <= data.len() {
        if data[i] == 0x42 && data[i + 1] == 0x82 {
            let size_byte = data[i + 2];

            // Decode EBML variable-length integer.
            let length = size_byte.leading_zeros() as usize + 1;

            if length > 8 || i + 2 + length > data.len() {
                return false;
            }

            let mut size = (size_byte & (0xFF >> length)) as usize;

            for j in 1..length {
                size = match size.checked_mul(256) {
                    Some(value) => value | data[i + 2 + j] as usize,
                    None => return false,
                };
            }

            let start = i + 2 + length;

            let end = match start.checked_add(size) {
                Some(end) if end <= data.len() => end,
                _ => return false,
            };

            return &data[start..end] == b"webm" || &data[start..end] == b"webm\0";
        }

        i += 1;
    }

    false
}
