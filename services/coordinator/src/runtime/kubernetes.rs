//! Kubernetes-native session runtime.
//!
//! Replaces the Docker daemon with the cluster API: Coordinator runs as a
//! Pod with a ServiceAccount, the SA has RBAC to create Pods in a
//! dedicated namespace, and each session spawns one session Pod. There
//! is no host Docker socket; the cluster API is the boundary.
//!
//! Keep untrusted session workloads separate from the runner's credentials.
//! Images must work without in-container mounts or host administration.

use crate::config::ServerConfig;
use crate::runtime::workload::{
    build_container_env, ContainerConfig, ContainerSession, ContainerStats,
};
use crate::runtime::Runtime;

use anyhow::{Context, Result};
use async_trait::async_trait;
use k8s_openapi::api::core::v1::{
    Capabilities, Container, EnvVar, HostPathVolumeSource, Pod, PodSecurityContext, PodSpec,
    SecurityContext, Volume, VolumeMount,
};
use k8s_openapi::apimachinery::pkg::apis::meta::v1::ObjectMeta;
use kube::api::{Api, DeleteParams, ListParams, LogParams, PostParams};
use kube::Client;
use std::collections::BTreeMap;
use std::time::Duration;

fn session_security() -> SecurityContext {
    SecurityContext {
        allow_privilege_escalation: Some(false),
        privileged: Some(false),
        run_as_non_root: Some(true),
        capabilities: Some(Capabilities {
            drop: Some(vec!["ALL".into()]),
            ..Default::default()
        }),
        seccomp_profile: Some(k8s_openapi::api::core::v1::SeccompProfile {
            type_: "RuntimeDefault".into(),
            ..Default::default()
        }),
        ..Default::default()
    }
}

#[derive(Clone)]
pub struct KubernetesRunner {
    client: Client,
    namespace: String,
    node_selector: BTreeMap<String, String>,
    /// Host path the wayland socket lives on (same hostPath that
    /// Coordinator mounts at `XDG_RUNTIME_DIR`). Defaults to whatever the
    /// `COORDINATOR_HOST_XDG_RUNTIME_DIR` env var resolves to.
    host_xdg: String,
    /// Persistent state root on the host. Used for the `apps_state/<id>`
    /// per-app directory. Mirrors `COORDINATOR_HOST_STATE_DIR` from the
    /// Docker path.
    host_state_dir: String,
    cache_host: Option<String>,
    cache_claim: Option<String>,
}

impl KubernetesRunner {
    pub(super) fn new(client: Client, config: &ServerConfig) -> Self {
        let node_selector = parse_node_selector(&config.k8s_session_node_selector);
        let host_xdg = std::env::var("COORDINATOR_HOST_XDG_RUNTIME_DIR")
            .unwrap_or_else(|_| "/tmp/coordinator-runtime".into());
        let host_state_dir = std::env::var("COORDINATOR_HOST_STATE_DIR").unwrap_or_else(|_| {
            std::env::var("COORDINATOR_STATE_DIR").unwrap_or_else(|_| "/etc/coordinator".into())
        });

        Self {
            client,
            namespace: config.k8s_session_namespace.clone(),
            node_selector,
            host_xdg,
            host_state_dir,
            cache_host: std::env::var("COORDINATOR_HOST_CACHE_DIR").ok(),
            cache_claim: std::env::var("COORDINATOR_CACHE_PVC").ok(),
        }
    }

    fn pods(&self) -> Api<Pod> {
        Api::namespaced(self.client.clone(), &self.namespace)
    }

    fn build_pod(
        &self,
        app: &ContainerConfig,
        session: &ContainerSession,
        inventory: Option<String>,
    ) -> Result<Pod> {
        anyhow::ensure!(
            !app.valve_apparmor,
            "The Valve AppArmor profile requires Docker"
        );
        let name = format!("coordinator-{}", session.session_id);
        let home = app.home().map(|(owner, key)| HostPathVolumeSource {
            path: format!("{}/apps_state/{owner}/{key}", self.host_state_dir),
            type_: Some("DirectoryOrCreate".into()),
        });
        let container_xdg = "/tmp/sockets";
        let session_dir = super::sockets::session_socket_dir(&self.host_xdg, &session.session_id);

        let env: Vec<EnvVar> = build_container_env(app, session, container_xdg)
            .into_iter()
            .filter_map(|kv| {
                kv.split_once('=').map(|(k, v)| EnvVar {
                    name: k.to_string(),
                    value: Some(v.to_string()),
                    ..Default::default()
                })
            })
            .collect();

        let mut volumes = vec![
            // Wayland sockets — shared with the coordinator pod via hostPath.
            // Requires the pods to co-locate on the same node; the chart
            // pins both via nodeSelector.
            Volume {
                name: "wayland".into(),
                host_path: Some(HostPathVolumeSource {
                    path: session_dir.clone(),
                    type_: Some("Directory".into()),
                }),
                ..Default::default()
            },
            Volume {
                name: "app-state".into(),
                host_path: home,
                empty_dir: app.temporary().then(|| {
                    k8s_openapi::api::core::v1::EmptyDirVolumeSource {
                        size_limit: Some(Quantity("2Gi".into())),
                        ..Default::default()
                    }
                }),
                ..Default::default()
            },
        ];

        let mut volume_mounts = vec![
            VolumeMount {
                name: "wayland".into(),
                mount_path: container_xdg.into(),
                ..Default::default()
            },
            VolumeMount {
                name: "app-state".into(),
                mount_path: "/home/retro".into(),
                ..Default::default()
            },
        ];

        let report_groups = inventory
            .as_ref()
            .map(|_| vec![i64::from(super::inventory::REPORT_GROUP)]);
        if let Some(path) = inventory {
            volumes.push(Volume {
                name: "launcher-inventory".into(),
                host_path: Some(HostPathVolumeSource {
                    path,
                    type_: Some("Directory".into()),
                }),
                ..Default::default()
            });
            volume_mounts.push(VolumeMount {
                name: "launcher-inventory".into(),
                mount_path: super::inventory::MOUNT.into(),
                ..Default::default()
            });
        }
        for package in super::packages::requested(&app.env)? {
            let name = format!("package-{}", package.slot);
            let mut volume = Volume {
                name: name.clone(),
                ..Default::default()
            };
            let mut mount = VolumeMount {
                name,
                read_only: Some(true),
                mount_path: format!("{}/{}", super::packages::MOUNT, package.slot),
                ..Default::default()
            };
            if let Some(claim) = self.cache_claim.as_ref().filter(|v| !v.is_empty()) {
                volume.persistent_volume_claim = Some(
                    k8s_openapi::api::core::v1::PersistentVolumeClaimVolumeSource {
                        claim_name: claim.clone(),
                        read_only: Some(true),
                    },
                );
                mount.sub_path = Some(package.directory);
            } else {
                let cache = self
                    .cache_host
                    .as_deref()
                    .filter(|p| p.starts_with('/') && *p != "/")
                    .context("Session packages require a shared cache volume")?;
                super::docker::validate_directory(&format!("/cache/{}", package.directory))?;
                volume.host_path = Some(HostPathVolumeSource {
                    path: format!("{cache}/{}", package.directory),
                    type_: Some("Directory".into()),
                });
            }
            volumes.push(volume);
            volume_mounts.push(mount);
        }
        // Only pass nodes provisioned by this runner for the current player.
        for (index, node) in session.pad_devices.iter().enumerate() {
            let name = format!("pad-{index}");
            volumes.push(Volume {
                name: name.clone(),
                host_path: Some(HostPathVolumeSource {
                    path: node.clone(),
                    type_: Some("CharDevice".into()),
                }),
                ..Default::default()
            });
            volume_mounts.push(VolumeMount {
                name,
                mount_path: node.clone(),
                ..Default::default()
            });
        }
        if !session.pad_devices.is_empty() {
            volumes.push(Volume {
                name: "udev".into(),
                host_path: Some(HostPathVolumeSource {
                    path: format!("{session_dir}/udev"),
                    type_: Some("Directory".into()),
                }),
                ..Default::default()
            });
            volume_mounts.push(VolumeMount {
                name: "udev".into(),
                mount_path: "/run/udev".into(),
                read_only: Some(true),
                ..Default::default()
            });
        }

        if let Some(device) = app.gpu.as_ref().and_then(|g| g.render.clone()) {
            volumes.push(Volume {
                name: "dri".into(),
                host_path: Some(HostPathVolumeSource {
                    path: device.clone(),
                    type_: Some("CharDevice".into()),
                }),
                ..Default::default()
            });
            volume_mounts.push(VolumeMount {
                name: "dri".into(),
                mount_path: device,
                ..Default::default()
            });
        }

        let security_context = session_security();
        let (memory, cpu, _) = crate::runtime::workload::session_limits(app.runner_limits);
        let mut limits = BTreeMap::new();
        use k8s_openapi::apimachinery::pkg::api::resource::Quantity;
        if let Some(bytes) = memory {
            limits.insert("memory".to_string(), Quantity(bytes.to_string()));
        }
        if let Some(nanos) = cpu {
            limits.insert("cpu".to_string(), Quantity(format!("{nanos}n")));
        }
        let container = Container {
            resources: (!limits.is_empty()).then_some(
                k8s_openapi::api::core::v1::ResourceRequirements {
                    limits: Some(limits),
                    ..Default::default()
                },
            ),
            name: "app".into(),
            image: Some(app.image.clone()),
            args: app.runner_args(),
            env: Some(env),
            volume_mounts: Some(volume_mounts),
            security_context: Some(security_context),
            ..Default::default()
        };

        let mut labels = BTreeMap::new();
        labels.insert(
            "app.kubernetes.io/name".into(),
            "coordinator-session".into(),
        );
        labels.insert("coordinator.session-id".into(), session.session_id.clone());

        Ok(Pod {
            metadata: ObjectMeta {
                name: Some(name),
                namespace: Some(self.namespace.clone()),
                labels: Some(labels),
                ..Default::default()
            },
            spec: Some(PodSpec {
                containers: vec![container],
                enable_service_links: Some(false),
                automount_service_account_token: Some(false),
                volumes: Some(volumes),
                restart_policy: Some("Never".into()),
                node_name: std::env::var("COORDINATOR_K8S_NODE_NAME").ok(),
                node_selector: if self.node_selector.is_empty() {
                    None
                } else {
                    Some(self.node_selector.clone())
                },
                // Pin the session pod to the same uid/gid range as the
                // coordinator pod so the shared hostPath wayland sockets
                // are readable. 1000 matches the GOW image's `retro` user.
                security_context: Some(PodSecurityContext {
                    fs_group: Some(1000),
                    supplemental_groups: report_groups,
                    run_as_user: Some(1000),
                    run_as_group: Some(1000),
                    ..Default::default()
                }),
                ..Default::default()
            }),
            ..Default::default()
        })
    }

    async fn wait_for_running(&self, name: &str) -> Result<()> {
        let deadline = std::time::Instant::now() + Duration::from_secs(30);
        while std::time::Instant::now() < deadline {
            let pod = self.pods().get(name).await.context("Pod fetch failed")?;
            if let Some(phase) = pod.status.as_ref().and_then(|s| s.phase.as_deref()) {
                if phase == "Running" {
                    return Ok(());
                }
                if phase == "Failed" {
                    anyhow::bail!("Pod {} entered Failed phase", name);
                }
            }
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
        anyhow::bail!("Pod {} did not become Running within 30s", name);
    }
}

#[async_trait]
impl Runtime for KubernetesRunner {
    async fn ping(&self) -> Result<()> {
        // Lightweight check: list pods with limit=1. Fails fast if the
        // SA doesn't have permission or the API is unreachable.
        self.pods()
            .list(&ListParams::default().limit(1))
            .await
            .context("kube list-pods ping failed")?;
        Ok(())
    }

    async fn start(
        &self,
        config: &ContainerConfig,
        session: &ContainerSession,
        _request: &super::launch::LaunchRequest,
    ) -> Result<super::Started> {
        anyhow::ensure!(
            config.build.is_none(),
            "Managed installations need the Docker installation mount"
        );
        let inventory = super::inventory::prepare(config, &self.host_state_dir, true).await?;
        let pod = self.build_pod(config, session, inventory)?;
        let name = pod
            .metadata
            .name
            .clone()
            .expect("pod name set in build_pod");
        let pods = self.pods();

        // Best-effort delete of any leftover pod with the same name.
        let _ = pods.delete(&name, &DeleteParams::default()).await;

        pods.create(&PostParams::default(), &pod)
            .await
            .with_context(|| format!("create pod {name}"))?;
        log::info!("Created game pod");

        self.wait_for_running(&name).await?;
        log::info!("Game pod running");
        Ok(super::Started {
            name,
            runner_pin: None,
        })
    }

    async fn gamepad_address(&self, name: &str) -> Result<std::net::Ipv4Addr> {
        let ip = self.pods().get(name).await?.status.and_then(|s| s.pod_ip);
        super::game_network::address(ip.as_deref())
    }

    async fn wait_for_exit(&self, name: &str) -> i64 {
        let pods = self.pods();
        loop {
            match pods.get(name).await {
                Ok(pod) => {
                    if let Some(status) = pod.status.as_ref() {
                        if let Some(phase) = status.phase.as_deref() {
                            if phase == "Succeeded" {
                                return 0;
                            }
                            if phase == "Failed" {
                                let code = status
                                    .container_statuses
                                    .as_ref()
                                    .and_then(|cs| cs.first())
                                    .and_then(|cs| cs.state.as_ref())
                                    .and_then(|s| s.terminated.as_ref())
                                    .map(|t| i64::from(t.exit_code))
                                    .unwrap_or(137);
                                return code;
                            }
                        }
                    }
                }
                Err(kube::Error::Api(e)) if e.code == 404 => {
                    // Pod was deleted out from under us (operator action,
                    // GC). Treat as a SIGKILL exit.
                    return 137;
                }
                Err(_) => {
                    log::warn!("Failed to poll game pod exit status");
                }
            }
            tokio::time::sleep(Duration::from_secs(2)).await;
        }
    }

    async fn dump_logs(&self, name: &str, tail_lines: usize) {
        let params = LogParams {
            tail_lines: Some(tail_lines as i64),
            ..Default::default()
        };
        match self.pods().logs(name, &params).await {
            Ok(body) => {
                for line in body.lines() {
                    log::warn!("Game pod: {}", super::docker::redact_log_line(line));
                }
            }
            Err(_) => {
                log::warn!("Failed to read game pod logs");
            }
        }
    }

    async fn stop(&self, name: &str) -> Result<()> {
        let params = DeleteParams::default().grace_period(10);
        match self.pods().delete(name, &params).await {
            Ok(_) => {
                log::info!("Deleted game pod");
                Ok(())
            }
            Err(kube::Error::Api(e)) if e.code == 404 => Ok(()),
            Err(e) => Err(anyhow::Error::new(e)).context("delete pod"),
        }
    }

    async fn stats(&self, _name: &str) -> Result<ContainerStats> {
        // Pod-level CPU/memory stats require the metrics-server API
        // (metrics.k8s.io/v1beta1), which isn't always installed. Return
        // a zeroed snapshot so the API contract still works; operators
        // who want real numbers should scrape the per-pod cgroup
        // metrics through Prometheus on the node.
        Ok(ContainerStats {
            cpu_percent: 0.0,
            mem_used: 0,
            mem_limit: 0,
        })
    }
}

fn parse_node_selector(raw: &str) -> BTreeMap<String, String> {
    let mut selector = BTreeMap::new();
    if raw.trim().is_empty() {
        return selector;
    }
    if let Ok(parsed) = serde_json::from_str::<BTreeMap<String, String>>(raw) {
        return parsed;
    }
    // Fallback: comma-separated key=value pairs so simple deployments
    // don't need to write JSON in env strings.
    for piece in raw.split(',') {
        if let Some((k, v)) = piece.split_once('=') {
            selector.insert(k.trim().to_string(), v.trim().to_string());
        }
    }
    selector
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn game_pod_contains_only_session_sockets_and_its_own_input() {
        let config = kube::Config::new("http://127.0.0.1:8001".parse().unwrap());
        let runner = KubernetesRunner {
            client: Client::try_from(config).unwrap(),
            namespace: "games".into(),
            node_selector: Default::default(),
            host_xdg: "/state/runtime".into(),
            host_state_dir: "/state/data".into(),
            cache_claim: Some("runner-cache".into()),
            cache_host: None,
        };
        let mut app = ContainerConfig {
            gpu: None,
            runner_limits: Default::default(),
            build: None,
            valve_apparmor: false,
            title: "Test".into(),
            image: "local/test".into(),
            env: vec![],
            mounts: vec![],
            app_id: None,
            owner_sub: "tester".into(),
        };
        let session = ContainerSession {
            pad_devices: vec!["/dev/input/event8".into()],
            session_id: "one".into(),
            width: 1280,
            height: 720,
            fps: 60,
            wayland_display: None,
            audio_sink: None,
        };
        app.valve_apparmor = true;
        assert!(runner.build_pod(&app, &session, None).is_err());
        app.valve_apparmor = false;
        let digest = "d".repeat(64);
        app.env.push(format!("STREAMARR_RUNNER_PACKAGE={digest}"));
        let pod = runner
            .build_pod(&app, &session, None)
            .unwrap()
            .spec
            .unwrap();
        let package = pod.containers[0]
            .volume_mounts
            .as_ref()
            .unwrap()
            .iter()
            .find(|m| m.mount_path == "/run/streamarr-packages/runner")
            .unwrap();
        assert_eq!(package.read_only, Some(true));
        assert_eq!(package.sub_path, Some(format!("runner-packages/{digest}")));
        let volume = pod
            .volumes
            .as_ref()
            .unwrap()
            .iter()
            .find(|v| v.name == package.name)
            .unwrap();
        let claim = volume.persistent_volume_claim.as_ref().unwrap();
        assert_eq!(claim.claim_name, "runner-cache");
        assert_eq!(claim.read_only, Some(true));
        assert!(pod.containers[0].args.is_none());
        app.env.push("STREAMARR_WINE_VERSION=11.23".into());
        app.env
            .push(format!("STREAMARR_RUNTIME_PACKAGE={}", "b".repeat(64)));
        let pinned = runner
            .build_pod(&app, &session, None)
            .unwrap()
            .spec
            .unwrap();
        let wine = &pinned.containers[0];
        assert_eq!(wine.args.as_ref().unwrap(), &["wine-pinned"]);
        let mounts = wine.volume_mounts.as_ref().unwrap();
        assert!(mounts
            .iter()
            .any(|m| m.mount_path == "/run/streamarr-packages/runner"));
        let runtime = mounts
            .iter()
            .find(|m| m.mount_path == "/run/streamarr-packages/runtime")
            .unwrap();
        assert_eq!(runtime.read_only, Some(true));
        assert_eq!(
            runtime.sub_path,
            Some(format!("runner-packages/{}", "b".repeat(64)))
        );
        app.env.clear();
        app.app_id = Some(format!("guest:{}", uuid::Uuid::new_v4().simple()));
        let temporary = runner
            .build_pod(&app, &session, None)
            .unwrap()
            .spec
            .unwrap();
        app.app_id = None;
        let volumes = temporary.volumes.unwrap();
        let home = volumes
            .iter()
            .find(|volume| volume.name == "app-state")
            .unwrap();
        assert!(home.host_path.is_none());
        assert_eq!(
            home.empty_dir
                .as_ref()
                .unwrap()
                .size_limit
                .as_ref()
                .unwrap()
                .0,
            "2Gi"
        );
        let spec = runner
            .build_pod(&app, &session, None)
            .unwrap()
            .spec
            .unwrap();
        assert_eq!(spec.automount_service_account_token, Some(false));
        assert!(spec
            .security_context
            .as_ref()
            .unwrap()
            .supplemental_groups
            .is_none());
        assert!(!spec.containers[0]
            .volume_mounts
            .as_ref()
            .unwrap()
            .iter()
            .any(|m| m.mount_path == super::super::inventory::MOUNT));
        let paths: Vec<_> = spec
            .volumes
            .unwrap()
            .into_iter()
            .filter_map(|v| v.host_path.map(|p| p.path))
            .collect();
        assert!(paths
            .iter()
            .any(|path| path == "/state/runtime/sessions/one"));
        assert!(paths.iter().any(|path| path == "/dev/input/event8"));
        assert!(paths.iter().all(|path| !matches!(
            path.as_str(),
            "/dev/uinput" | "/state/runtime" | "/dev/input"
        )));
        let security = spec.containers[0].security_context.as_ref().unwrap();
        assert_eq!(security.allow_privilege_escalation, Some(false));
        assert_eq!(security.run_as_non_root, Some(true));
        assert_eq!(
            security.seccomp_profile.as_ref().unwrap().type_,
            "RuntimeDefault"
        );
        assert!(security.capabilities.as_ref().unwrap().add.is_none());
        let report_path = "/state/data/apps_state/.launcher_inventory/owner/profile";
        let with_inventory = runner
            .build_pod(&app, &session, Some(report_path.into()))
            .unwrap()
            .spec
            .unwrap();
        assert_eq!(
            with_inventory.security_context.unwrap().supplemental_groups,
            Some(vec![i64::from(super::super::inventory::REPORT_GROUP)])
        );
        let mount = with_inventory.containers[0]
            .volume_mounts
            .as_ref()
            .unwrap()
            .iter()
            .find(|m| m.mount_path == super::super::inventory::MOUNT)
            .unwrap();
        assert_ne!(mount.read_only, Some(true));
        let source = with_inventory
            .volumes
            .unwrap()
            .into_iter()
            .find(|v| v.name == mount.name)
            .unwrap()
            .host_path
            .unwrap();
        assert_eq!(source.path, report_path);
    }

    #[test]
    fn parses_json_node_selector() {
        let selector = parse_node_selector(r#"{"node-role":"gpu","zone":"eu-west"}"#);
        assert_eq!(selector.get("node-role").map(String::as_str), Some("gpu"));
        assert_eq!(selector.get("zone").map(String::as_str), Some("eu-west"));
    }

    #[test]
    fn parses_kv_node_selector() {
        let selector = parse_node_selector("node-role=gpu, zone=eu-west");
        assert_eq!(selector.get("node-role").map(String::as_str), Some("gpu"));
        assert_eq!(selector.get("zone").map(String::as_str), Some("eu-west"));
    }

    #[test]
    fn empty_selector_parses_to_empty_map() {
        assert!(parse_node_selector("").is_empty());
        assert!(parse_node_selector("   ").is_empty());
    }
}
