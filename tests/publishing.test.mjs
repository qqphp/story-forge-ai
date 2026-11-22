import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import test from "node:test";
import { createServer } from "vite";

test("TurboPush exports one exact path with escaped metadata and old-title fallback", async()=>{
 const server=await createServer({server:{middlewareMode:true,hmr:false,watch:null},appType:"custom",optimizeDeps:{noDiscovery:true,include:[]}});
 try {
  const {turboPushJson,WorkflowDetails}=await server.ssrLoadModule("/app/features/workflows/WorkflowDetails.tsx");
  const task={book_title:'有"引号"的书',description:'第一段\n第二段',video_title:'《书》——真实',videos:[{url:'/media/video.mp4',orientation:'landscape',absolute_path:'E:\\作品\\横版.mp4'},{url:'/media/missing.mp4'}]};
  const payload=JSON.parse(turboPushJson(task,task.videos[0].absolute_path));
  assert.deepEqual(payload,{files:['E:\\作品\\横版.mp4'],title:task.video_title,desc:task.description});
  assert.equal(JSON.parse(turboPushJson({...task,video_title:''},'x')).title,'《有"引号"的书》');
  assert.equal(JSON.parse(turboPushJson({book_title:'《流浪地球》'},'x')).title,'《流浪地球》');
  const html=renderToStaticMarkup(createElement(WorkflowDetails,{task}));
  assert.match(html,/作品参数/);assert.match(html,/当前保存值/);assert.match(html,/文件缺失或路径无效/);assert.match(html,/disabled=""/);
  const snapshot=renderToStaticMarkup(createElement(WorkflowDetails,{task:{...task,voices:['new'],creation_params:{voices:['original']}}}));
  assert.match(snapshot,/original/);assert.doesNotMatch(snapshot,/历史保存值/);
 } finally {await server.close()}
});
