//! GStreamer pipeline pieces split by responsibility.

pub(crate) mod encoder;

pub(crate) mod adapter;
pub mod bridge;
pub mod compositor;
#[cfg(test)]
mod hardware;
pub mod timing;
pub mod video;
pub mod vulkan;
