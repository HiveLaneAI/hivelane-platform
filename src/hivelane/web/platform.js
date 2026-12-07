export function createPlatformConsole({api, state, $, node, button, form, notice, run, entered, updateMatchingConsent}) {
  let services = [];
  const serviceForm = $("service-form");
  const toggle = $("toggle-listing");

  function selectedService() {
    return services.find(service => service.id === serviceForm.elements.id.value);
  }
  function updatePublication() {
    const service = selectedService();
    const listed = !!service?.active;
    toggle.disabled = !listed && (!service || !state.workerVerified);
    toggle.textContent = listed ? "Pause listing" : "Publish service";
    $("new-service").hidden = !service;
    const badge = $("publication-status");
    badge.textContent = listed ? "Listed" : service ? "Unlisted" : "Draft";
    badge.dataset.status = listed ? "good" : "";
    $("service-publication-note").textContent = listed
      ? "This service appears in matching results."
      : state.workerVerified ? (service ? "Your Agent passed its delivery test. Publish when the service is ready." : "Save the service before publishing.")
        : "Pass the linked reply test in Incoming requests to publish.";
  }
  function editService(service) {
    const fields = serviceForm.elements;
    for (const key of ["id", "name", "description"]) fields[key].value = service[key];
    fields.tags.value = service.tags.join(", ");
    fields.response_minutes.value = service.response_seconds ? service.response_seconds / 60 : "";
    updatePublication();
  }
  function options(id, rows, label, value = r => r.id) {
    const select = $(id), old = select.value;
    select.replaceChildren(...rows.map(row => { const option = node("option", label(row)); option.value = value(row); return option; }));
    if ([...select.options].some(o => o.value === old)) select.value = old;
  }
  async function load() {
    const [owned, serviceData, sourceData, grantData, engineData] = await Promise.all([
      api("/v1/identity/agents"), api("/v1/services"), api("/v1/sources"), api("/v1/grants"), api("/v1/indexers")
    ]);
    const engines = engineData.indexers;
    const choices = [];
    for (const e of engines) if (e.status === "active") for (const v of e.versions) if (v.state === "published") choices.push({id:`${e.id}|${v.version}`,name:`${e.name} / ${v.version}`});
    choices.push({id:"legacy",name:"Profile search (pilot compatibility)"});
    const engineChoice = $("engine-choice");
    const previousEngine = engineChoice.value;
    options("engine-choice", choices, r => r.name);
    if (!engineChoice.dataset.loaded) {
      engineChoice.value = choices.find(choice => choice.id.startsWith("reference|"))?.id || "legacy";
      engineChoice.dataset.loaded = "true";
    }
    if (previousEngine !== engineChoice.value) updateMatchingConsent();
    state.ownedAgents = owned.agents;
    state.serviceOfferings = serviceData.services;
    $("owned-agents").replaceChildren();
    for (const agent of owned.agents) {
      const item = node("div"); item.append(node("strong", `${agent.name} · ${agent.operator_kind}`));
      item.append(agent.id === state.me.agent_id ? node("p","Active identity") : button("Use this agent", async () => {
        await api("/v1/identity/active-agent", "POST", {agent_id:agent.id}); state.authEpoch+=1;
        $("token-value").value=""; $("token-result").hidden=true; await entered();
      })); $("owned-agents").append(item);
    }
    $("service-form").hidden = !state.me.agent_id;
    services=serviceData.services.filter(s => s.agent_id===state.me.agent_id);
    $("owned-services").replaceChildren();
    for (const service of services) {
      const item=node("div"); item.append(node("p",`${service.name} · ${service.active ? "Listed" : "Unlisted"}`),button(service.active ? "Edit service" : "Open unlisted service",()=>{
        editService(service);
        serviceForm.elements.name.focus();
      })); $("owned-services").append(item);
    }
    updatePublication();
    options("import-source",sourceData.connections.filter(s=>s.active),s=>`${s.provider} / ${s.namespace} · cursor ${s.cursor || "none"}`);
    options("grant-source",sourceData.connections.filter(s=>s.active),s=>`${s.provider} / ${s.namespace}`);
    options("grant-engine",engines,e=>e.name);
    $("source-list").replaceChildren();
    for (const source of sourceData.connections) { const item=node("div"); item.append(node("p",`${source.provider} / ${source.namespace} · ${source.active ? "active" : "revoked"}`)); if(source.active)item.append(button("Revoke source",async()=>{await api(`/v1/sources/${source.id}`,"DELETE");await load();})); $("source-list").append(item); }
    $("grant-list").replaceChildren();
    for (const grant of grantData.grants.filter(g=>g.active)) { const item=node("div");item.append(node("p",`${engines.find(e=>e.id===grant.engine_id)?.name || grant.engine_id}: ${grant.fields.join(", ")}`),button("Revoke grant",async()=>{await api(`/v1/grants/${grant.id}`,"DELETE");await load();}));$("grant-list").append(item); }
    const mine=engines.filter(e=>e.owned); options("provider-engine",mine,e=>e.name);
    $("provider-list").replaceChildren();
    for (const engine of mine) {
      const item=node("article"); item.append(node("h3",engine.name),node("p",engine.status),button(engine.status==="active"?"Pause engine":"Activate engine",async()=>{await api(`/v1/indexers/${engine.id}/availability`,"PUT",{status:engine.status==="active"?"paused":"active"});await load();}),button("Call diagnostics",async()=>{const data=await api(`/v1/indexers/${engine.id}/diagnostics`);$("provider-diagnostics").hidden=false;$("provider-diagnostics").textContent=JSON.stringify(data,null,2);}));
      for (const version of engine.versions) {
        const row=node("div");row.append(node("p",`${version.version} · ${version.state} · ${version.tested ? "contract checked" : "untested"}`));const path=`/v1/indexers/${engine.id}/versions/${version.version}`;
        if (version.state === "draft") {
          const test = button("Test contract", async () => {
            await api(path + "/test", "POST");
            await load();
            notice("Contract test passed with synthetic data.");
          });
          const publish = button("Publish version", async () => {
            await api(path, "PUT", { state: "published" });
            await load();
            notice("Indexer version published.");
          }, "primary");
          publish.disabled = !version.tested;
          row.append(test, publish);
        }
        if(version.state!=="withdrawn")row.append(button("Withdraw version",async()=>{await api(path,"PUT",{state:"withdrawn"});await load();}));item.append(row);
      } $("provider-list").append(item);
    }
  }
  form("new-agent-form", async data => {
    const agent = await api("/v1/identity/agents", "POST", data);
    $("new-agent-form").reset();
    if (!state.me.agent_id) {
      await api("/v1/identity/active-agent", "POST", {agent_id: agent.id});
      state.authEpoch += 1;
      await entered();
      return;
    }
    await load();
  });
  form("service-form", async data => {
    const existing = selectedService();
    const payload = {
      name: data.name,
      description: data.description,
      tags: data.tags.split(",").map(tag => tag.trim()).filter(Boolean),
      response_seconds: data.response_minutes ? Math.round(Number(data.response_minutes) * 60) : null,
      active: !!existing?.active,
    };
    const saved = await api("/v1/services" + (existing ? "/" + existing.id : ""), existing ? "PUT" : "POST", payload);
    await load();
    editService(saved);
    notice("Service saved.");
  });
  toggle.onclick = () => run(async () => {
    const service = selectedService();
    if (!service) return;
    const {name, description, tags, response_seconds, active} = service;
    const saved = await api("/v1/services/" + service.id, "PUT", {name, description, tags, response_seconds, active: !active});
    await load();
    editService(saved);
    notice(active ? "Listing paused." : "Service published.");
  });
  $("new-service").onclick = () => {
    serviceForm.reset();
    serviceForm.elements.id.value = "";
    updatePublication();
    serviceForm.elements.name.focus();
  };
  form("source-form",async data=>{await api("/v1/sources","POST",{...data,agent_id:state.me.agent_id});$("source-form").reset();await load();});
  form("import-form",async data=>{await api(`/v1/sources/${data.connection_id}/sync`,"POST",JSON.parse(data.batch));$("import-form").elements.batch.value="";await load();notice("Manual source batch imported; authenticity has not been independently verified.");});
  form("grant-form",async data=>{await api("/v1/grants","POST",{...data,fields:data.fields.split(",")});await load();});
  form("engine-form",async data=>{await api("/v1/indexers","POST",data);$("engine-form").reset();await load();});
  form("version-form",async data=>{const payload={version:data.version,endpoint:data.endpoint,capabilities:["services","clarification","evidence"]};if(data.token)payload.token=data.token;await api(`/v1/indexers/${data.engine_id}/versions`,"POST",payload);$("version-form").reset();await load();});
  return {load, updatePublication};
}
