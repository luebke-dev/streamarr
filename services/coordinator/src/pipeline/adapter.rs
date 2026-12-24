//! Match GStreamer factories to a session's render device, including on hosts
//! with a discrete GPU and an iGPU. Factory registration order is not PCI order.
use gst::prelude::*;
use gstreamer as gst;
use std::{collections::BTreeMap, ffi::CString, sync::OnceLock};

#[derive(Default)]
pub(crate) struct Adapter {
    // Canonical element in the pipeline recipe -> device-specific factory.
    factories: BTreeMap<&'static str, String>,
    pub cuda: Option<u32>,
}

fn cuda_ordinal(pci: &str) -> Option<u32> {
    use libloading::Library;
    use std::ffi::{c_char, c_int, c_uint};
    type Init = unsafe extern "C" fn(c_uint) -> c_int;
    type Lookup = unsafe extern "C" fn(*mut c_int, *const c_char) -> c_int;
    static DRIVER: OnceLock<Option<Library>> = OnceLock::new();
    let address = CString::new(pci).ok()?;
    // SAFETY: Load only the system CUDA driver. Both signatures match cuda.h,
    // the library stays alive, and the pointers outlive the synchronous call.
    unsafe {
        let driver = DRIVER
            .get_or_init(|| Library::new("libcuda.so.1").ok())
            .as_ref()?;
        let init = driver.get::<Init>(b"cuInit\0").ok()?;
        let lookup = driver.get::<Lookup>(b"cuDeviceGetByPCIBusId\0").ok()?;
        let mut id = -1;
        if init(0) == 0 && lookup(&mut id, address.as_ptr()) == 0 {
            return u32::try_from(id).ok();
        }
    }
    None
}

// Only accept registered factory names with the expected device suffix.
// The factory is inserted into a GStreamer pipeline, never a free-form name.
fn canonical(name: &str, cuda: bool) -> Option<&'static str> {
    if cuda {
        return ["nvh264enc", "nvh265enc", "nvav1enc"]
            .into_iter()
            .find(|base| {
                name == *base
                    || name
                        .strip_prefix(base.strip_suffix("enc").unwrap())
                        .and_then(|n| n.strip_prefix("device"))
                        .and_then(|n| n.strip_suffix("enc"))
                        .is_some_and(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
            });
    }
    let rest = name.strip_prefix("va")?;
    ["vah264enc", "vah264lpenc", "vah265enc", "vapostproc"]
        .into_iter()
        .find(|base| {
            rest.strip_suffix(&base[2..]).is_some_and(|s| {
                s.is_empty()
                    || s.to_ascii_lowercase()
                        .strip_prefix("renderd")
                        .is_some_and(|idx| {
                            !idx.is_empty() && idx.bytes().all(|c| c.is_ascii_digit())
                        })
            })
        })
}

impl Adapter {
    pub fn detect(node: &str) -> Self {
        let mut selected = Self::default();
        let Some((vendor, pci)) = crate::media::gpu::render_device(node) else {
            return selected;
        };
        let plugin = if vendor == "NVIDIA" {
            let Some(id) = cuda_ordinal(&pci) else {
                log::warn!("No matching CUDA device for {node}, using software video encoding");
                return selected;
            };
            selected.cuda = Some(id);
            "nvcodec"
        } else {
            "va"
        };
        for feature in gst::Registry::get().features_by_plugin(plugin) {
            let name = feature.name();
            let Some(base) = canonical(&name, selected.cuda.is_some()) else {
                continue;
            };
            let Ok(element) = gst::ElementFactory::make(&name).build() else {
                continue;
            };
            let matches = if let Some(id) = selected.cuda {
                element.find_property("cuda-device-id").is_some()
                    && element.property_value("cuda-device-id").get::<u32>().ok() == Some(id)
            } else {
                element.find_property("device-path").is_some()
                    && element
                        .property_value("device-path")
                        .get::<String>()
                        .ok()
                        .as_deref()
                        == Some(node)
            };
            if matches {
                selected.factories.insert(base, name.to_string());
            }
        }
        selected
    }

    pub fn available(&self, name: &str) -> bool {
        if name.starts_with("nv") || name.starts_with("va") {
            return self.factories.contains_key(name)
                && (!name.starts_with("va") || self.factories.contains_key("vapostproc"));
        }
        gst::ElementFactory::find(name).is_some()
    }

    pub fn factory<'a>(&'a self, name: &'a str) -> &'a str {
        self.factories.get(name).map_or(name, String::as_str)
    }

    pub fn map_pipeline(&self, mut recipe: String) -> String {
        for (base, device) in &self.factories {
            if base != device {
                recipe = recipe.replace(base, device);
            }
        }
        recipe
    }

    /// The upload elements can be instantiated without a compositor CUDA
    /// context when the source is CPU memory. Keep them on the selected GPU.
    pub fn bind(&self, pipeline: &gst::Pipeline) {
        let Some(id) = self.cuda else { return };
        for element in pipeline.iterate_elements().into_iter().flatten() {
            if !element
                .factory()
                .is_some_and(|f| f.name().starts_with("cuda"))
            {
                continue;
            }
            if let Some(prop) = element.find_property("cuda-device-id") {
                if prop.flags().contains(glib::ParamFlags::WRITABLE)
                    && !prop.flags().contains(glib::ParamFlags::CONSTRUCT_ONLY)
                    && prop.value_type() == i32::static_type()
                {
                    element.set_property("cuda-device-id", id as i32);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restrict_names_to_per_card_factories() {
        assert_eq!(canonical("nvh264device2enc", true), Some("nvh264enc"));
        assert_eq!(canonical("nvav1enc", true), Some("nvav1enc"));
        assert_eq!(canonical("nvh264device0enc ! other", true), None);
        assert_eq!(canonical("nvautogpuh264enc", true), None);
        assert_eq!(canonical("varenderD129h265enc", false), Some("vah265enc"));
        assert_eq!(canonical("varenderd129postproc", false), Some("vapostproc"));
        assert_eq!(canonical("vaapih264enc", false), None);
        assert_eq!(canonical("vah264lpenc", false), Some("vah264lpenc"));
    }

    #[test]
    fn pin_conversion_and_encoding_for_each_receiver() {
        let mut card = Adapter::default();
        assert!(!card.available("nvh264enc"));
        card.factories
            .insert("vah264enc", "varenderD129h264enc".to_owned());
        assert!(!card.available("vah264enc"));
        card.factories
            .insert("vapostproc", "varenderD129postproc".to_owned());
        assert!(card.available("vah264enc"));
        assert_eq!(
            card.map_pipeline("vapostproc ! vah264enc rate-control=cbr".into()),
            "varenderD129postproc ! varenderD129h264enc rate-control=cbr"
        );
        assert_eq!(card.factory("vah264enc"), "varenderD129h264enc");
        assert!(!card.available("nvh264enc"));
    }
}
