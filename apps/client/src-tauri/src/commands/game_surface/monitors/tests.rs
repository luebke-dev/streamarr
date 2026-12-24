use super::*;
use std::time::{Duration, Instant};

fn dispatch_for(ms: u64) {
    let finish = Instant::now() + Duration::from_millis(ms);
    while Instant::now() < finish {
        while gtk::events_pending() {
            gtk::main_iteration_do(false);
        }
        std::thread::sleep(Duration::from_millis(3));
    }
}

fn frame(y: u8, u: u8, v: u8) -> gstreamer::Sample {
    let n = 320 * 180;
    let mut image = vec![y; n];
    image.resize(n + n / 4, u);
    image.resize(n + n / 2, v);
    let caps = gstreamer::Caps::builder("video/x-raw")
        .field("width", 320)
        .field("height", 180)
        .field("format", "I420")
        .build();
    let buffer = gstreamer::Buffer::from_mut_slice(image);
    gstreamer::Sample::builder()
        .caps(&caps)
        .buffer(&buffer)
        .build()
}

// Run in an isolated two-output Wayland session. This uses the production GTK
// output lifecycle and GL compositor. No game, account or network is needed.
#[test]
#[ignore = "requires a test compositor with two Wayland outputs"]
fn move_and_return_player_two() {
    gtk::init().unwrap();
    gstreamer::init().unwrap();
    let root = gtk::Window::new(gtk::WindowType::Toplevel);
    root.set_title("Couch Play test");
    root.set_decorated(false);
    root.set_app_paintable(true);
    root.set_visual(
        gtk::prelude::WidgetExt::screen(&root)
            .unwrap()
            .rgba_visual()
            .as_ref(),
    );
    root.connect_draw(|_, cr| {
        cr.set_operator(gtk::cairo::Operator::Source);
        cr.set_source_rgba(0., 0., 0., 0.);
        let _ = cr.paint();
        glib::Propagation::Stop
    });
    root.fullscreen();
    root.show_all();
    dispatch_for(250);
    let base = root.window().unwrap();
    let display = base.display();
    let primary = display.monitor_at_window(&base).unwrap();
    let handle = handles(&base, primary.geometry()).unwrap();
    let mut main = GameSurface::new(handle, false, true).unwrap();
    root.queue_draw();
    let size = [handle.width, handle.height];
    let (a, b) = (frame(81, 90, 240), frame(145, 54, 34));
    let split = [([0., 0., 0.5, 1.], &a), ([0.5, 0., 0.5, 1.], &b)];
    main.draw_grid(size, split.into_iter()).unwrap();
    eprintln!("Split screen ready");
    dispatch_for(750);
    let (i, other) = available(&base).into_iter().next().unwrap();
    assert_ne!(other, primary);
    let target = id(i, &other);
    let (parent, handle) = create(&base, &target).unwrap();
    let aux = parent.window.upgrade().unwrap();
    dispatch_for(250);
    assert_eq!(
        display.monitor_at_window(&aux.window().unwrap()),
        Some(other)
    );
    let mut second = Output::new(target, parent, handle).unwrap();
    let full = [0., 0., 1., 1.];
    for _ in 0..3 {
        main.draw_grid(size, [(full, &a)].into_iter()).unwrap();
        second
            .surface
            .draw_grid(second.size, [(full, &b)].into_iter())
            .unwrap();
        dispatch_for(40);
    }
    eprintln!("Two monitors ready");
    dispatch_for(750);
    // The test compositor may also remove the secondary output at this
    // point. Both paths invalidate the window before releasing its parent.
    if display.n_monitors() > 1 {
        assert!(!second.closed());
        aux.close();
        dispatch_for(100);
    }
    assert!(second.closed());
    assert!(aux.is_mapped());
    drop(second);
    dispatch_for(100);
    assert!(!aux.is_mapped());
    main.draw_grid(size, split.into_iter()).unwrap();
    eprintln!("Returned to split screen");
    dispatch_for(750);
    drop(main);
    root.close();
    dispatch_for(50);
}
