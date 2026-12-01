// Disposable Hebrew equipment fixture. Drives the same renderer and real SQLite worker as any project.
const {ensure,login,main} = require("../../scripts/application_preview.cjs");
main(async (page, input) => {
  const action = key=>page.locator('[data-action="'+key+'"]');
  const row = name=>page.locator("[data-record-id]").filter({has:page.getByText(name,{exact:true})});
  const name = "מקרן כיתתי", other = "חצובה מקצועית";
  let stage = "editor_login";
  try {
    await login(page,"editor",input.editor);
    async function add(item,quantity,state){
      await action("create").click();
      await page.locator("[name=name]").fill(item);
      ensure(await page.locator("[name=location]").count()===0,"storage_field_already_present");
      await page.locator("[name=quantity]").fill(String(quantity));
      await page.locator("[name=state]").selectOption(state);
      await action("save").click(); await row(item).waitFor();
    }
    if(!input.followup){
      stage = "initial_crud";
      await add(name,2,"זמין"); await add(other,4,"בשימוש"); await add("פריט זמני",1,"בתיקון");
      await row("פריט זמני").locator('[data-action=delete]').click(); await action("confirm-delete").click();
      await row("פריט זמני").waitFor({state:"detached"});
      await row(name).locator('[data-action=edit]').click();
      await page.locator("[name=quantity]").fill("3"); await action("save").click();
      await row(name).locator('[data-field=quantity]').filter({hasText:/^3$/}).waitFor();
      stage = "filter_results";
      await page.locator('[name=search]').fill("מקרן"); await action("apply-filters").click();
      await row(other).waitFor({state:"detached"});await row(name).waitFor();
      await page.locator('[name=search]').fill(""); await page.locator('[data-filter=state]').selectOption("בשימוש");
      await action("apply-filters").click(); await row(name).waitFor({state:"detached"});await row(other).waitFor();
      await page.locator('[data-filter=state]').selectOption("");await action("apply-filters").click();await row(name).waitFor();
    }else{
      stage = "followup_preservation";
      ensure(await row(name).getAttribute("data-record-id")===input.row_id &&
        await row(name).locator('[data-field=quantity]').textContent()==="3","changed_prior_record");
      await row(name).locator('[data-action=edit]').click();
      const location = page.locator("[name=location]");
      ensure(!(await location.evaluate(input=>input.required)),"storage_field_required");
      await location.fill("ארון צפוני");await action("save").click();
      await row(name).getByText("ארון צפוני").waitFor(); await row(other).waitFor();
    }
    const id = await row(name).getAttribute("data-record-id");
    stage = "reader_permissions";
    await action("logout").click(); await login(page,"reader",input.reader);
    ensure((await page.locator("[data-action=create],[data-action=edit],[data-action=delete]").count())===0,"reader_write_controls");
    const status = await page.evaluate(async()=>{
      const {csrf} = await (await fetch("api/session")).json();
      const denied = await fetch("api/records",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
        body:JSON.stringify({name:"בדיקת הרשאה",state:"זמין",quantity:1})});
      return denied.status;
    });
    ensure(status===403 && await page.locator("[data-total]").textContent()==="2" &&
      await page.locator('[data-group="זמין"]').textContent()==="1" &&
      await page.locator('[data-group="בשימוש"]').textContent()==="1","incorrect_role_or_counts");
    return {verified:true,row_id:id};
  }catch(error){error.previewCode ||= stage;throw error;}
});
