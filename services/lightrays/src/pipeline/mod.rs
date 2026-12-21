//! GStreamer pipeline pieces split by responsibility.

pub mod bridge;
pub mod compositor;
#[cfg(test)]
mod hardware;
pub mod timing;
pub mod video;
pub mod vulkan;
