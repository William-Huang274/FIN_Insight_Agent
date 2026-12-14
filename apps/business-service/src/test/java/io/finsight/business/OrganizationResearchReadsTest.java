package io.finsight.business;

import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.transaction.PlatformTransactionManager;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;

class OrganizationResearchReadsTest {
    @Test
    @EnabledIfEnvironmentVariable(named="FINSIGHT_TEST_POSTGRES_URL",matches=".+")
    void pageVisibilityMatchesSingleDraftChecks() throws Exception {
        String fixture;
        try(var stream=getClass().getResourceAsStream("/history-visibility.sql")){
            fixture=new String(Objects.requireNonNull(stream).readAllBytes(),java.nio.charset.StandardCharsets.UTF_8);
        }
        try(var db=java.sql.DriverManager.getConnection(System.getenv("FINSIGHT_TEST_POSTGRES_URL"))){
            db.setReadOnly(true);
            for(String who:List.of("viewer","admin","revoked","outside")){
                var expected=switch(who){
                    case "viewer" -> List.of(1,3);
                    case "admin" -> List.of(1,2,11);
                    default -> List.<Integer>of();
                };
                for(boolean batch:List.of(false,true)){
                    String query=batch?OrganizationResearchReads.VISIBLE_PAGE.substring(5):
                        "visible_drafts AS ("+OrganizationResearchDrafts.VISIBLE+") ";
                    Object[] params=batch?new Object[]{who,1,who,1,1,who}:new Object[]{1,who,who,1,who};
                    try(var statement=db.prepareStatement(fixture+query+"SELECT id FROM visible_drafts ORDER BY id")){
                        for(int i=0;i<params.length;i++)statement.setObject(i+1,params[i]);
                        var actual=new ArrayList<Integer>();
                        try(var rows=statement.executeQuery()){while(rows.next())actual.add(rows.getInt(1));}
                        assertEquals(expected,actual);
                    }
                }
            }
        }
    }

    @Test void onlyVisiblePageGetsCompactBindings() {
        var project=UUID.randomUUID();
        var first=UUID.randomUUID();
        var json=new ObjectMapper();
        var db=new JdbcTemplate(){
            @Override public List<Map<String,Object>> queryForList(String sql,Object... args) {
                if(!sql.startsWith("WITH permitted"))return List.of(Map.of("id",project));
                assertTrue(sql.contains(ProjectResources.SOURCE_ACCESS));
                assertTrue(sql.contains(ProjectResources.LINK_ACCESS));
                assertArrayEquals(new Object[]{"viewer",project,"viewer",project,project,"viewer",0},args);
                var rows=new ArrayList<Map<String,Object>>();
                for(int i=0;i<31;i++) {
                    var r=new HashMap<String,Object>();
                    r.put("execution_id",i==0?first:new UUID(0,i));
                    r.put("title","visible");
                    if(sql.contains("AS frozen_as_of")) {
                        r.put("question","a question");
                        r.put("request_body","{\"execution\":{\"mode\":\"test\"},\"extra\":\"private payload\"}");
                        r.put("frozen_as_of","2025-12-31");
                        r.put("configuration_digest","frozen");
                        r.put("closed",false);
                    }
                    rows.add(r);
                }
                return rows;
            }
        };
        var reads=new OrganizationResearchReads(db,null,json,mock(PlatformTransactionManager.class));
        var req=new MockHttpServletRequest();
        req.setAttribute("owner","viewer");
        var old=json.valueToTree(reads.list(req,project,0,false));
        var compact=json.valueToTree(reads.list(req,project,0,true));
        assertEquals(old.path("items"),compact.path("items"));
        assertFalse(old.has("read_bindings"));
        assertEquals(30,compact.path("next_offset").asInt());
        assertEquals(30,compact.path("read_bindings").size());
        var grant=compact.path("read_bindings").path(first.toString());
        assertEquals("viewer",grant.path("reader").asText());
        assertEquals("test",grant.at("/prepare_request/execution/mode").asText());
        assertTrue(grant.path("prepare_request_digest").asText().startsWith("sha256:"));
        assertFalse(compact.toString().contains("private payload"));
        req.removeAttribute("owner");
        assertThrows(ApiFailure.class,()->reads.list(req,project,0,true));
    }
}
