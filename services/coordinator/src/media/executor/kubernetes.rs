//! Batch Jobs run beside Coordinator on its storage node, independently of
//! the optional gaming namespace. Only explicitly mounted media roots cross
//! the boundary. In particular no runner credentials or socket are inherited.
use super::{Backend, Work};
use anyhow::{Context, Result};
use async_trait::async_trait;
use k8s_openapi::api::{
    batch::v1::Job,
    core::v1::{LocalObjectReference, Pod, Toleration, Volume, VolumeMount},
};
use kube::{
    api::{DeleteParams, PostParams},
    Api, Client,
};
use serde_json::json;
use std::time::Duration;
use tokio::sync::oneshot;

pub(super) struct KubernetesJobs {
    jobs: Api<Job>,
    template: Template,
}

struct Template {
    name: String,
    uid: String,
    node: String,
    volumes: Vec<(Volume, VolumeMount)>,
    tolerations: Vec<Toleration>,
    pull_secrets: Vec<LocalObjectReference>,
    dri: bool,
}

impl Template {
    fn from_pod(pod: Pod) -> Result<(Self, String)> {
        let spec = pod.spec.context("Missing runner Pod specification")?;
        let container = spec
            .containers
            .into_iter()
            .find(|c| c.name == "coordinator")
            .context("Missing coordinator container")?;
        let mut volumes = vec![];
        let mut dri = false;
        let sources = spec.volumes.unwrap_or_default();
        for mut mount in container.volume_mounts.unwrap_or_default() {
            let Some(source) = sources.iter().find(|v| v.name == mount.name) else {
                continue;
            };
            if mount.mount_path == "/dev/dri"
                && source
                    .host_path
                    .as_ref()
                    .is_some_and(|p| p.path == "/dev/dri")
            {
                dri = true;
            }
            if !super::media_root(&mount.mount_path) {
                continue;
            }
            let trusted = source.persistent_volume_claim.is_some()
                || source
                    .host_path
                    .as_ref()
                    .is_some_and(|p| p.path.starts_with('/') && p.path != "/");
            anyhow::ensure!(
                trusted && mount.sub_path_expr.is_none(),
                "Media roots require a shared hostPath or PVC"
            );
            mount.read_only = Some(super::read_only(&mount.mount_path));
            mount.mount_propagation = None;
            volumes.push((source.clone(), mount));
        }
        anyhow::ensure!(
            volumes.iter().any(|(_, m)| m.mount_path == "/temp"),
            "Missing shared /temp mount"
        );
        Ok((
            Self {
                name: pod.metadata.name.context("Missing runner Pod name")?,
                uid: pod.metadata.uid.context("Missing runner Pod UID")?,
                node: spec.node_name.context("Missing runner node")?,
                volumes,
                tolerations: spec.tolerations.unwrap_or_default(),
                pull_secrets: spec.image_pull_secrets.unwrap_or_default(),
                dri,
            },
            container.image.context("Missing runner image")?,
        ))
    }

    fn build(&self, work: &Work) -> Result<Job> {
        let mut sources =
            vec![json!({"name":"media-scratch","emptyDir":{"medium":"Memory","sizeLimit":"64Mi"}})];
        let mut mounts = vec![json!({"name":"media-scratch","mountPath":"/tmp"})];
        let selected = work.mounts(self.volumes.iter().map(|(_, m)| m.mount_path.as_str()))?;
        for (volume, mount) in &self.volumes {
            if selected.contains(&mount.mount_path.as_str()) {
                if !sources.iter().any(|v| v["name"] == volume.name) {
                    sources.push(json!(volume));
                }
                mounts.push(json!(mount));
            }
        }
        let mut groups = Vec::new();
        let mut limits = json!({});
        let mut env = vec![json!({"name":"HOME","value":"/tmp"})];
        if let Some(card) = work.gpu.as_ref() {
            if let Some(id) = card.nvidia_id() {
                limits["nvidia.com/gpu"] = json!("1");
                env.push(
                    json!({"name":"NVIDIA_DRIVER_CAPABILITIES","value":work.plan.nvidia_capabilities()}),
                );
                if id.starts_with("GPU-") {
                    env.push(json!({"name":"CUDA_VISIBLE_DEVICES","value":id}));
                }
            } else if let Some(path) = card.render.as_ref() {
                use std::os::unix::fs::MetadataExt;
                anyhow::ensure!(
                    self.dri && path.starts_with("/dev/dri/renderD"),
                    "Render node not granted to runner"
                );
                groups.push(std::fs::metadata(path)?.gid());
                sources
                    .push(json!({"name":"media-dri","hostPath":{"path":path,"type":"CharDevice"}}));
                mounts.push(json!({"name":"media-dri","mountPath":path}));
            }
        }
        let labels = json!({"app.kubernetes.io/component":"coordinator-media"});
        // Kubelet expands $(VAR) and $$ in command arguments. Preserve
        // literal filenames and shell text by escaping every dollar first.
        let args: Vec<_> = work
            .argv()?
            .into_iter()
            .skip(1)
            .map(|arg| arg.replace('$', "$$"))
            .collect();
        let template = json!({
            "metadata":{"labels":labels},
            "spec":{
                "automountServiceAccountToken":false,"enableServiceLinks":false,
                "restartPolicy":"Never","terminationGracePeriodSeconds":1,
                "affinity":{"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":{
                    "nodeSelectorTerms":[{"matchFields":[{"key":"metadata.name","operator":"In","values":[self.node]}]}]
                }}},
                "imagePullSecrets":self.pull_secrets,"tolerations":self.tolerations,
                "securityContext":{
                    "runAsNonRoot":true,"runAsUser":1001,"runAsGroup":1001,
                    "supplementalGroups":groups,"seccompProfile":{"type":"RuntimeDefault"}
                },
                "containers":[{
                    "name":"media","image":work.image,"imagePullPolicy":"IfNotPresent",
                    "command":["/bin/bash"],"args":args,"env":env,
                    "securityContext":{
                        "allowPrivilegeEscalation":false,"readOnlyRootFilesystem":true,
                        "capabilities":{"drop":["ALL"]}
                    },
                    "resources":{"limits":limits},"volumeMounts":mounts
                }],
                "volumes":sources
            }
        });
        Ok(serde_json::from_value(json!({
            "apiVersion":"batch/v1","kind":"Job",
            "metadata":{"name":work.name(),"labels":labels,"ownerReferences":[{
                "apiVersion":"v1","kind":"Pod","name":self.name,"uid":self.uid
            }]},
            "spec":{"backoffLimit":0,"activeDeadlineSeconds":work.timeout.as_secs(),
                "ttlSecondsAfterFinished":120,"template":template}
        }))?)
    }
}

impl KubernetesJobs {
    pub async fn discover(client: Client) -> Result<(Self, String)> {
        let name = std::env::var("COORDINATOR_K8S_POD_NAME")
            .or_else(|_| std::env::var("HOSTNAME"))
            .context("Missing Coordinator Pod name")?;
        Self::from_runner(client, &name).await
    }

    async fn from_runner(client: Client, name: &str) -> Result<(Self, String)> {
        let pod = Api::<Pod>::default_namespaced(client.clone())
            .get(name)
            .await?;
        let (template, image) = Template::from_pod(pod)?;
        Ok((
            Self {
                jobs: Api::default_namespaced(client),
                template,
            },
            image,
        ))
    }
}

#[async_trait]
impl Backend for KubernetesJobs {
    async fn run(&self, work: &Work, mut ready: Option<oneshot::Sender<()>>) -> Result<bool> {
        let job = self.template.build(work)?;
        self.jobs.create(&PostParams::default(), &job).await?;
        let name = work.name();
        let mut interval = Duration::from_millis(180);
        loop {
            let job = self.jobs.get(&name).await?;
            if let Some(status) = job.status {
                let done = status.succeeded.unwrap_or(0) > 0;
                if done || status.ready.unwrap_or(0) > 0 {
                    if let Some(tx) = ready.take() {
                        let _ = tx.send(());
                    }
                }
                if done {
                    return Ok(true);
                }
                if status.failed.unwrap_or(0) > 0
                    || status
                        .conditions
                        .unwrap_or_default()
                        .iter()
                        .any(|c| c.type_ == "Failed" && c.status == "True")
                {
                    return Ok(false);
                }
            }
            tokio::time::sleep(interval).await;
            interval = (interval * 2).min(Duration::from_secs(2));
        }
    }

    async fn remove(&self, name: &str) -> Result<()> {
        match self.jobs.delete(name, &DeleteParams::foreground()).await {
            Ok(_) => Ok(()),
            Err(kube::Error::Api(e)) if e.code == 404 => Ok(()),
            Err(err) => Err(err.into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::{Plan, Source};
    use super::*;
    use crate::media::recipe::Analyze;
    fn runner() -> Pod {
        serde_json::from_value(json!({
            "metadata":{"name":"runner-a","uid":"uid-1"},
            "spec":{"nodeName":"node-bound",
            "containers":[{"name":"coordinator","image":"runner:1",
                "env":[{"name":"COORDINATOR_JWT_SECRET","value":"sentinel"}],
                "volumeMounts":[{"name":"input","mountPath":"/library"},{"name":"output","mountPath":"/temp"},
                    {"name":"cache","mountPath":"/cache"},{"name":"key","mountPath":"/keys"}]}],
            "volumes":[{"name":"input","persistentVolumeClaim":{"claimName":"film-library"}},
                {"name":"output","hostPath":{"path":"/storage/temporary"}},
                {"name":"cache","hostPath":{"path":"/storage/cache"}},
                {"name":"key","secret":{"secretName":"signing-secret"}}]}})).unwrap()
    }

    #[test]
    fn only_the_media_volumes_follow_the_job() {
        let (template, image) = Template::from_pod(runner()).unwrap();
        assert_eq!(image, "runner:1");
        let source = Source {
            path: "/library/a $(HOME).mkv".into(),
            file: std::fs::File::open("/dev/null").unwrap(),
        };
        let work = Work::new(Plan::Analysis(Analyze::Probe), Some(source), None, None).unwrap();
        let job = template.build(&work).unwrap();
        let text = serde_json::to_string(&job).unwrap();
        for secret in [
            "sentinel",
            "signing-secret",
            "/storage/cache",
            "docker.sock",
        ] {
            assert!(!text.contains(secret));
        }
        let spec = job.spec.unwrap();
        assert_eq!(spec.backoff_limit, Some(0));
        assert_eq!(spec.active_deadline_seconds, Some(30));
        let pod = spec.template.spec.unwrap();
        assert_eq!(pod.automount_service_account_token, Some(false));
        assert_eq!(pod.restart_policy.as_deref(), Some("Never"));
        let c = &pod.containers[0];
        let mounts = c.volume_mounts.as_ref().unwrap();
        assert_eq!(mounts.len(), 3);
        assert_eq!(mounts[1].read_only, Some(true));
        assert_eq!(mounts[2].read_only, Some(false));
        assert!(c
            .args
            .as_ref()
            .unwrap()
            .iter()
            .any(|a| a == "/library/a $$(HOME).mkv"));
        assert!(text.contains("node-bound") && text.contains("film-library"));
    }

    #[tokio::test]
    async fn media_only_runner_discovers_starts_polls_and_removes_a_namespaced_job() {
        use axum::{
            routing::{get, post},
            Json, Router,
        };
        use std::sync::atomic::{AtomicU8, Ordering};
        use std::sync::Arc;
        let work = Work::new(Plan::Encoders, None, None, None).unwrap();
        let collection = "/apis/batch/v1/namespaces/streamarr-test/jobs";
        let url = format!("{collection}/{}", work.name());
        let created = Arc::new(std::sync::OnceLock::<Job>::new());
        let polls = Arc::new(AtomicU8::new(0));
        let store = created.clone();
        let statuses = created.clone();
        let count = polls.clone();
        let router = Router::new()
            .route(
                "/api/v1/namespaces/streamarr-test/pods/runner-a",
                get(|| async { Json(runner()) }),
            )
            .route(
                collection,
                post(move |Json(job): Json<Job>| async move {
                    store.set(job.clone()).unwrap();
                    Json(job)
                }),
            )
            .route(
                &url,
                get(move || async move {
                    let mut j = statuses.get().unwrap().clone();
                    j.status = Some(if count.fetch_add(1, Ordering::Relaxed) == 0 {
                        serde_json::from_value(json!({"active":1, "ready":1})).unwrap()
                    } else {
                        serde_json::from_value(json!({"succeeded":1})).unwrap()
                    });
                    Json(j)
                })
                .delete(move || async move { Json(created.get().unwrap().clone()) }),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let mut cfg = kube::Config::new(
            format!("http://{}", listener.local_addr().unwrap())
                .parse()
                .unwrap(),
        );
        cfg.default_namespace = "streamarr-test".into();
        let server = tokio::spawn(async move { axum::serve(listener, router).await.unwrap() });
        let (backend, _) = KubernetesJobs::from_runner(Client::try_from(cfg).unwrap(), "runner-a")
            .await
            .unwrap();
        let (tx, rx) = oneshot::channel();
        assert!(backend.run(&work, Some(tx)).await.unwrap());
        rx.await.unwrap();
        assert_eq!(polls.load(Ordering::Relaxed), 2);
        backend.remove(&work.name()).await.unwrap();
        server.abort();
    }

    #[test]
    fn unshareable_mounts_do_not_turn_into_local_paths() {
        let mut pod = runner();
        let volume = &mut pod.spec.as_mut().unwrap().volumes.as_mut().unwrap()[1];
        volume.host_path = None;
        volume.empty_dir = Some(Default::default());
        assert!(Template::from_pod(pod).is_err());
    }
}
