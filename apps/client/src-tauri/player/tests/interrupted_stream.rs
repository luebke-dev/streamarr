#![cfg(feature = "libmpv")]

use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::Arc;
use std::time::{Duration, Instant};
use streamarr_desktop_player::libmpv::{InProcessPlayer, Libmpv};
use streamarr_desktop_player::mpv::{PlayerOptions, PlayerState};

// A tiny silent YUV stream. Serve only the first second, then simulate
// a freshly negotiated stream starting at the last displayed frame.
fn serve(frames: usize, promised: usize) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/clip.y4m", listener.local_addr().unwrap());
    std::thread::spawn(move || {
        let (mut client, _) = listener.accept().unwrap();
        drop(listener);
        let mut request = [0; 4096];
        client.read_exact(&mut request[..4]).unwrap();
        let _ = client.read(&mut request).unwrap();
        let header = "YUV4MPEG2 W64 H48 F25:1 Ip A1:1 C420jpeg\n";
        let pixels = [128_u8; 64 * 48 * 3 / 2];
        let length = header.len() + promised * (6 + pixels.len());
        write!(
            client,
            "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: {length}\r\n\r\n{header}"
        )
        .unwrap();
        for _ in 0..frames {
            client.write_all(b"FRAME\n").unwrap();
            client.write_all(&pixels).unwrap();
        }
    });
    url
}

#[test]
fn broken_http_body_does_not_finish_the_episode() {
    let mpv = Arc::new(Libmpv::create().unwrap());
    let options = PlayerOptions {
        extra_args: vec!["--vo=null".to_string(), "--audio=no".to_string()],
        ..Default::default()
    };
    let mut resume = 0.0_f64;
    for interrupted in [true, false] {
        let url = if interrupted {
            serve(25, 75)
        } else {
            let remaining = 75 - (resume * 25.0).round() as usize;
            serve(remaining, remaining)
        };
        let player = InProcessPlayer::prepare(mpv.clone(), &options).unwrap();
        mpv.set_option("vo", "null").unwrap();
        player.load(&url).unwrap();
        let mut state = PlayerState {
            duration: 3.0,
            ..Default::default()
        };
        let deadline = Instant::now() + Duration::from_secs(12);
        loop {
            assert!(Instant::now() < deadline, "missing end-file");
            let Some(event) = player.next_event(Duration::from_millis(100)) else {
                continue;
            };
            if event["event"] == "file-loaded" {
                state.loaded = true;
            }
            if event["name"] == "time-pos" {
                if let Some(t) = event["data"].as_f64() {
                    state.position = resume + t;
                }
            }
            if event["event"] == "end-file" {
                let failed = event["error"].as_i64().unwrap_or_default() < 0;
                eprintln!("end-file at {}s, mpv error={failed}", state.position);
                assert!(state.position > 0.0);
                assert_eq!(state.finish_file(failed), !interrupted);
                resume = state.position;
                break;
            }
        }
        player.stop().unwrap();
    }
}
